"""Copy iCloud calendars into one Google calendar so Home Base can show them.

Runs every few minutes on GitHub Actions. Reads iCloud over CalDAV with an
Apple app-specific password, then adds, changes or removes events on the
Google calendar named by GOOGLE_CALENDAR_ID so it matches iCloud.

Only events this script made (marked hb=1) are ever changed or removed.
The log prints counts only, never event titles, because this repository is
public and so are its Actions logs.
"""
import datetime as dt
import hashlib
import json
import os
import sys
import time
from zoneinfo import ZoneInfo

TZ = ZoneInfo(os.environ.get("TZ_NAME") or "America/New_York")
PAST_DAYS, FUTURE_DAYS = 2, 120
DEFAULT_CALS = "Reardon Box Family Compound, Talulah Time, Work, Home, Fun, Family"
DEFAULT_FEEDS = "First 40 Days|https://thepatrickreardon-sys.github.io/Thefirst40days/feed/aR5SXx0iAMyxzaGMWc4VX44y.ics"


def norm(s):
    return "".join(ch for ch in str(s).lower() if ch.isalnum())


def is_date_only(v):
    return isinstance(v, dt.date) and not isinstance(v, dt.datetime)


def convert(ev, cal_label):
    """One expanded iCloud event -> (key, Google event body), or None."""
    if str(ev.get("STATUS", "")).upper() == "CANCELLED":
        return None
    s = ev.get("DTSTART")
    if s is None:
        return None
    s = s.dt
    e = ev.get("DTEND")
    e = e.dt if e is not None else None
    if e is None and ev.get("DURATION") is not None:
        e = s + ev.get("DURATION").dt
    if is_date_only(s):
        if e is None or not is_date_only(e) or e <= s:
            e = s + dt.timedelta(days=1)
        start, end, kt = {"date": s.isoformat()}, {"date": e.isoformat()}, s.isoformat()
    else:
        if s.tzinfo is None:
            s = s.replace(tzinfo=TZ)
        if e is None or is_date_only(e):
            e = s + dt.timedelta(hours=1)
        if e.tzinfo is None:
            e = e.replace(tzinfo=TZ)
        if e <= s:
            e = s + dt.timedelta(minutes=30)
        start = {"dateTime": s.isoformat(), "timeZone": str(TZ)}
        end = {"dateTime": e.isoformat(), "timeZone": str(TZ)}
        kt = s.astimezone(dt.timezone.utc).isoformat()
    uid = str(ev.get("UID", ""))
    key = hashlib.sha1(f"{cal_label}|{uid}|{kt}".encode()).hexdigest()[:40]
    desc = f"From iCloud: {cal_label}"
    note = str(ev.get("DESCRIPTION", "") or "").strip()
    if note:
        desc += "\n" + note[:1500]
    body = {
        "summary": (str(ev.get("SUMMARY", "") or "").strip() or "(No title)")[:300],
        "description": desc,
        "start": start,
        "end": end,
        "extendedProperties": {"private": {"hb": "1", "k": key}},
    }
    loc = str(ev.get("LOCATION", "") or "").strip()
    if loc:
        body["location"] = loc[:300]
    body["extendedProperties"]["private"]["h"] = hashlib.sha1(
        json.dumps(body, sort_keys=True).encode()).hexdigest()[:16]
    return key, body


def expand_ics(data, cal_label, start, end):
    import icalendar
    import recurring_ical_events
    out = []
    cal = icalendar.Calendar.from_ical(data)
    for ev in recurring_ical_events.of(cal).between(start, end):
        r = convert(ev, cal_label)
        if r:
            out.append(r)
    return out


def icloud_account(user, password, wanted, label_prefix, start, end):
    import caldav
    client = caldav.DAVClient(url="https://caldav.icloud.com/", username=user, password=password)
    want = {norm(w) for w in wanted}
    events, used = [], 0
    for cal in client.principal().calendars():
        name = (cal.get_display_name() or "").strip()
        if want and norm(name) not in want:
            continue
        label = (label_prefix + " · " if label_prefix else "") + name
        try:
            objs = cal.search(start=start, end=end, event=True, expand=False)
        except Exception as ex:  # reminders lists and odd calendars
            print(f"skipped one calendar ({type(ex).__name__})")
            continue
        used += 1
        for o in objs:
            try:
                events += expand_ics(o.data, label, start, end)
            except Exception as ex:
                print(f"skipped one event ({type(ex).__name__})")
    return events, used


def feed_events(spec, start, end):
    """Public .ics feeds, as 'Label|https://...' separated by commas."""
    import urllib.request
    out, used = [], 0
    for item in [x.strip() for x in spec.split(",") if x.strip()]:
        label, _, url = item.partition("|")
        if not url.startswith("https://"):
            continue
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "home-base-mirror"})
            data = urllib.request.urlopen(req, timeout=30).read()
            out += expand_ics(data, label.strip() or "Feed", start, end)
            used += 1
        except Exception as ex:
            print(f"skipped one feed ({type(ex).__name__})")
    return out, used


def google_service():
    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    info = json.loads(os.environ["GOOGLE_SA_JSON"])
    creds = service_account.Credentials.from_service_account_info(
        info, scopes=["https://www.googleapis.com/auth/calendar"])
    return build("calendar", "v3", credentials=creds, cache_discovery=False)


def call(req):
    for i in range(5):
        try:
            return req.execute()
        except Exception as ex:
            status = getattr(getattr(ex, "resp", None), "status", 0)
            if status in (403, 429, 500, 503) and i < 4:
                time.sleep(2 ** i)
                continue
            raise


def apply(svc, cal_id, wanted, start, end):
    existing, page = {}, None
    while True:
        r = call(svc.events().list(calendarId=cal_id, privateExtendedProperty="hb=1",
                                   timeMin=start.isoformat(), timeMax=end.isoformat(),
                                   singleEvents=True, maxResults=2500, pageToken=page))
        for it in r.get("items", []):
            p = it.get("extendedProperties", {}).get("private", {})
            existing.setdefault(p.get("k"), []).append((it["id"], p.get("h")))
        page = r.get("nextPageToken")
        if not page:
            break
    return plan_and_run(svc, cal_id, wanted, existing)


def plan_and_run(svc, cal_id, wanted, existing):
    added = changed = removed = 0
    for key, body in wanted.items():
        have = existing.pop(key, [])
        if not have:
            call(svc.events().insert(calendarId=cal_id, body=body)); added += 1
            continue
        (gid, h), dupes = have[0], have[1:]
        if h != body["extendedProperties"]["private"]["h"]:
            call(svc.events().update(calendarId=cal_id, eventId=gid, body=body)); changed += 1
        for gid2, _ in dupes:
            call(svc.events().delete(calendarId=cal_id, eventId=gid2)); removed += 1
    for have in existing.values():
        for gid, _ in have:
            call(svc.events().delete(calendarId=cal_id, eventId=gid)); removed += 1
    return added, changed, removed


def main():
    need = ["ICLOUD_USER", "ICLOUD_APP_PASSWORD", "GOOGLE_SA_JSON", "GOOGLE_CALENDAR_ID"]
    missing = [n for n in need if not os.environ.get(n)]
    if missing:
        print("Not set up yet — missing secrets: " + ", ".join(missing))
        return 0
    today = dt.datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    start, end = today - dt.timedelta(days=PAST_DAYS), today + dt.timedelta(days=FUTURE_DAYS)
    wanted, cal_count = {}, 0
    accounts = [(os.environ["ICLOUD_USER"], os.environ["ICLOUD_APP_PASSWORD"],
                 os.environ.get("ICLOUD_CALENDARS") or DEFAULT_CALS, "")]
    if os.environ.get("ICLOUD_USER_2") and os.environ.get("ICLOUD_APP_PASSWORD_2"):
        accounts.append((os.environ["ICLOUD_USER_2"], os.environ["ICLOUD_APP_PASSWORD_2"],
                         os.environ.get("ICLOUD_CALENDARS_2") or "",
                         os.environ.get("ICLOUD_LABEL_2") or "Elena"))
    for user, pw, cals, label in accounts:
        evs, used = icloud_account(user, pw, [c for c in cals.split(",") if c.strip()], label, start, end)
        cal_count += used
        for k, b in evs:
            wanted[k] = b
    fevs, fused = feed_events(os.environ.get("EXTRA_ICS") or DEFAULT_FEEDS, start, end)
    cal_count += fused
    for k, b in fevs:
        wanted[k] = b
    if cal_count == 0:
        print("No matching iCloud calendars found — check ICLOUD_CALENDARS. Nothing changed.")
        return 1
    a, c, r = apply(google_service(), os.environ["GOOGLE_CALENDAR_ID"], wanted, start, end)
    print(f"{cal_count} calendars, {len(wanted)} events · added {a}, changed {c}, removed {r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
