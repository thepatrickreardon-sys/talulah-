# iCloud → Google calendar mirror

Every 5 minutes (GitHub sometimes runs it a little later) this copies the
family's iCloud calendars into one Google calendar called **From iCloud**.
Home Base reads that Google calendar, so iCloud changes show up there.

Only events this job created are ever changed or deleted. The job log shows
counts only — no event names — because this repository is public.

## One-time setup

1. **Apple app password (Patrick).** appleid.apple.com → Sign-In and Security →
   App-Specific Passwords → make one called "Home Base".
2. **Google calendar.** In Google Calendar on a computer, create a new calendar
   called "From iCloud". In its settings, copy the **Calendar ID**.
3. **Google robot account.** console.cloud.google.com → new project "Home Base" →
   enable **Google Calendar API** → IAM & Admin → Service Accounts → create one →
   Keys → Add key → JSON (a file downloads). Copy the service account's email.
4. **Share the calendar with the robot.** Back in the "From iCloud" calendar's
   settings → Share with specific people → paste the robot's email →
   "Make changes to events".
5. **GitHub secrets.** This repo → Settings → Secrets and variables → Actions →
   New repository secret, one for each:
   - `ICLOUD_USER` — your Apple ID email
   - `ICLOUD_APP_PASSWORD` — the app password from step 1
   - `GOOGLE_CALENDAR_ID` — from step 2
   - `GOOGLE_SA_JSON` — open the JSON file from step 3 and paste all of it
6. **Run it.** Actions tab → "iCloud → Google calendar mirror" → Run workflow.

Optional: Elena's own calendars — add `ICLOUD_USER_2` and `ICLOUD_APP_PASSWORD_2`
with her Apple ID and her own app password. Her events are labelled "Elena · …".

Which calendars: by default "Reardon Box Family Compound, Talulah Time, Work,
Home, Fun, Family". To change it, add a repository **variable** (same page,
Variables tab) called `ICLOUD_CALENDARS` with a comma-separated list.

The First 40 Days helper schedule is copied in too, labelled "First 40 Days"
(from its public calendar feed). To change or add feeds, set a variable
`EXTRA_ICS` as `Label|https://…ics`, comma-separated.

GitHub pauses scheduled jobs in a public repo after 60 days with no commits
and emails you first; re-enable it from the Actions tab with one click.
