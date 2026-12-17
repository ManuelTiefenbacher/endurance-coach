# 🏃‍♂️🚴‍♂️🏊‍♂️ Endurance Coach

Personal health & performance tracker for endurance events. Every morning a GitHub Action pulls your
Garmin Connect data, computes training-load and recovery metrics, asks an AI coach (Google Gemini free tier
or Anthropic Claude) for coaching, and publishes
an **encrypted** web dashboard on GitHub Pages.

**Goals configured:** Vienna City Marathon (sub 3:10) → Moet Triathlon 70.3 (sub 5:00), see `config/users/manuel.yaml`.

## How it works

```
GitHub Actions (daily 01:00 CET Garmin sync with script-based advice; the AI coach runs when you press
*Generate AI* / *Update coach* on the dashboard, at your optional **daily run time**, or manual "Run workflow" with a note)
  ├─ coach/garmin.py    sleep, HRV, resting HR, stress, body battery, readiness, training status,
  │                     VO2max, activities, weight, race predictions  (garminconnect library)
  ├─ coach/metrics.py   CTL/ATL/TSB (fitness/fatigue/form), weekly volume per sport,
  │                     HRV/RHR/sleep trends + red flags, race countdown & training phase
  ├─ coach/ai.py        Gemini / Claude → readiness, today's workout, 7-day plan, health tips,
  │                     warnings, race outlook (structured JSON; rule-based fallback)
  └─ data/<user>/store.enc   AES-256-GCM encrypted per user, committed back to the repo
GitHub Pages: web/ dashboard → login name + password → decrypts u/<user>/store.enc in the browser
```

All health data is encrypted before it touches the repo or Pages, so the repo can be public
(GitHub Pages on a private repo needs a paid plan). Garmin tokens are encrypted separately with a key
that never reaches the browser.

## Setup

1. **Create a GitHub repo** and push this folder:
   ```powershell
   git remote add origin https://github.com/<you>/endurance-coach.git
   git push -u origin main
   ```
2. **Store Garmin tokens as secrets** (handles MFA; needs the GitHub CLI `gh`, logged in; your password is never stored):
   ```powershell
   python -m venv .venv; .\.venv\Scripts\pip install -r requirements.txt
   .\.venv\Scripts\python scripts\garmin_login.py      # sets GARMIN_TOKENS + GARMIN_TOKEN_KEY
   gh secret set DASHBOARD_PASSWORD                     # prompts with hidden input
   gh secret set GEMINI_API_KEY                         # or ANTHROPIC_API_KEY, see below
   ```
   Without `gh`, use `garmin_login.py --print` and add the secrets in the web UI.
3. **Repository secrets** (Settings → Secrets and variables → Actions):

   | Secret | Value |
   |---|---|
   | `DASHBOARD_PASSWORD` | A strong passphrase (it protects your health data, use 5+ random words) |
   | `GARMIN_TOKENS` | Set by `garmin_login.py` |
   | `GARMIN_TOKEN_KEY` | Set by `garmin_login.py` |
   | `GEMINI_API_KEY` | Free key from aistudio.google.com → *Get API key*. Free tier: Google may use the inputs (your health data) to improve its products |
   | `ANTHROPIC_API_KEY` | *Alternative*, paid (prepaid credit, ~$1–3/month), from console.anthropic.com; data not used for training |
   | `GARMIN_EMAIL` / `GARMIN_PASSWORD` | *Optional* fallback, only works without MFA |
   | `DISPATCH_TOKEN` | *Optional*, enables the "How do you feel?" box on the dashboard (see below) |

   With both keys set, Gemini is used. Optional repository **variables**: `COACH_PROVIDER`
   (`gemini` / `anthropic` / `auto`) and `COACH_MODEL` (comma-separated fallback list; defaults in
   `config/users/<user>.yaml`: free Gemini models `gemini-3.8-flash` → `gemini-4-hydrogen` → `gemini-3.6-flash`,
   or `claude-sonnet-5-5`). Free Gemini models are often overloaded; the coach then tries the next model.
4. **Enable Pages**: Settings → Pages → Source: **GitHub Actions**.
5. **First run**: Actions → *Daily sync & coach* → *Run workflow*. It backfills 120 days the first time.
6. Open `https://<you>.github.io/endurance-coach/` and log in with your login name (`manuel`) and password.
7. *Optional, feeling box*: GitHub → Settings → Developer settings → Fine-grained tokens → *Generate new
   token*: Repository access **Only select repositories → endurance-coach**, Permissions → Repository →
   **Actions: Read and write** (nothing else). Then `gh secret set DISPATCH_TOKEN -R <you>/endurance-coach`
   and run the workflow once. The token is published only encrypted with your dashboard password
   (`dispatch.enc` on Pages, never committed). Anyone who knows the password could trigger runs.

The workflow is capped at 45 minutes (40 for the sync/coach step, which handles every user in the daily
run); the AI gets a 12-minute budget per user (150 s per request) and otherwise the rule-based coach is used.

### Users (admin-managed secrets)

Alternative to self-service accounts below. Every user has a login name, their own password, Garmin account, goals and encrypted data:

| What | Where |
|---|---|
| Profile & goals | `config/users/<login>.yaml` (file name = login name: lower-case `a-z 0-9 - _`) |
| Data | `data/<login>/store.enc`, `data/<login>/garmin_tokens.enc` → Pages `u/<login>/` |
| Secrets | `DASHBOARD_PASSWORD_<LOGIN>`, `GARMIN_TOKENS_<LOGIN>`, `GARMIN_TOKEN_KEY_<LOGIN>` (upper case) |

The user with `primary: true` (manuel) can keep the plain secret names. Shared: `GEMINI_API_KEY` /
`ANTHROPIC_API_KEY`, `DISPATCH_TOKEN`. **Add a user**, e.g. `anna`:

```powershell
Copy-Item config\users\_template.yaml config\users\anna.yaml          # fill in profile + events, commit + push
.\.venv\Scripts\python scripts\garmin_login.py --user anna          # her Garmin login (MFA) -> GARMIN_TOKENS_ANNA + GARMIN_TOKEN_KEY_ANNA
gh secret set DASHBOARD_PASSWORD_ANNA                                 # her dashboard password
# .github/workflows/daily.yml, step "Sync Garmin...", env: add the three secrets, e.g.
#   DASHBOARD_PASSWORD_ANNA: ${{ secrets.DASHBOARD_PASSWORD_ANNA }}  (same for GARMIN_TOKENS_ANNA, GARMIN_TOKEN_KEY_ANNA)
gh workflow run daily.yml -f user=anna -f days=120                    # first sync (backfill)
```

Then she logs in with `anna` and her password. The daily run processes all users one after another; one
user's failure does not block the others. Dashboard requests (feeling, chat, Send to Garmin) only process
the logged-in user. Note: every user's dashboard receives the shared `DISPATCH_TOKEN` (encrypted with their
own password), so every user can start workflow runs, but nobody can decrypt another user's data.

### Self-service accounts (recommended)

The admin (the `primary` user) creates accounts in the dashboard; the users enter their own Garmin login
and Gemini key. **Nothing of theirs is stored as a repository secret and you never see it in plain text.**

1. One-time: create the key that protects the browser → workflow transfer (never written to disk):
   ```powershell
   .\.venv\Scripts\python -c "from coach import crypto; print(crypto.new_private_key_pem())" | gh secret set SESSION_PRIVATE_KEY -R <you>/endurance-coach
   ```
   Then run the workflow once (publishes the public part as `session-key.json`).
2. Admin: dashboard → 👤 (your name, top right) → **Admin · Users** → login name, display name,
   initial password (*Generate*) → *Create account*. Hand over login name + initial password.
3. User: logs in → must set a new password → **Connect Garmin** (email + password, then the MFA code if
   asked) → optionally adds a free **Gemini API key** (aistudio.google.com) for AI coaching; without one
   the rule-based coach is used. Everything can be changed later via 👤.

How it works: the browser encrypts the request (password, Garmin login, key) with the workflow's public key
(RSA-OAEP + AES-GCM), so workflow inputs and logs only show ciphertext. The workflow stores Garmin tokens,
the AI key and all data **encrypted with the user's password** (`data/<login>/*.enc`). Limits:

- No 01:00 sync for these accounts (the password is needed): the dashboard syncs when they open it (every 2 h at most),
  unless they choose a **daily run time** – then their password is kept sealed for the workflow
  (`data/<login>/autorun.sealed`, only `SESSION_PRIVATE_KEY` opens it; *Off* deletes it).
- A forgotten password cannot be reset – delete the account (👤 → Admin) and create it again.
- You control the workflow code, so this protects against reading stored data and logs, not against a
  deliberately modified workflow.
- Delete removes the profile and all data of the account; the primary account cannot be deleted.

### Daily run time

Settings → *Training time* → **Daily run with AI coach** (full hours, *Off* by default): every day at that time
(user's time zone) the workflow syncs Garmin and the AI coach writes new advice. An hourly workflow run
(*Daily run check*, cron `7 * * * *`) reads `data/schedule.json` (times and dates only, no health data) in a few
seconds without installing anything, and starts the real pipeline only when a user is due. GitHub schedules are
often 10–60 min late; a run still counts up to 4 h after its time, once per day (no retry every hour after a failure).

### Push notifications (one-time setup)

```powershell
.\.venv\Scripts\python -m coach.notify --new-key > vapid.pem
gh secret set VAPID_PRIVATE_KEY < vapid.pem; Remove-Item vapid.pem
```

The key signs the messages (Web Push / VAPID); its public half is published as `push-key.json`. Browser
subscriptions are sealed with `SESSION_PRIVATE_KEY` (`data/<login>/push.sealed`), so nobody reading the repo can
send messages to your phone. No email is used. Without the secret, the notification settings stay disabled.

## Daily use

- The dashboard updates every morning automatically.
- The page is grouped in collapsible sections (closed by default, each with a one-line summary):
  **Coach**, **Patterns · Health & recovery**, **Events · Race outlook**, **Data**, **Activities**.
- **Today's #1 priority** at the top: the single lever with the biggest payoff today for long-term
  performance and feeling better over the next days. The AI gets your local time, so advice generated in the
  evening only covers what is still possible today (wind-down, sleep) and tomorrow; a session already done today
  is not prescribed again.
- **Feedback on your last session** (top of Coach): an execution score (1-10) for the latest session from the
  last 2 days - planned vs done, heart-rate / pace / power zone vs the planned intensity, pacing evenness,
  training effect - with *Done well*, *To improve* and one takeaway. The script gives a short version, the AI a
  detailed one that also covers how you recovered and the last day. A *Technique* row compares the session's
  cadence, ground contact time, vertical ratio/oscillation, stride length and left/right balance (run), cadence
  (bike) or SWOLF (swim) with your comparable sessions of the last 90 days (runs at similar pace) and shows only
  the top 1-2 positives and watch-outs. Running dynamics need a compatible watch or HRM/running pod.
- **Coaching style**: demanding and challenging - sloppy execution is named plainly, good execution is praised
  specifically with numbers. Execution quality counts as much as volume.
- **Patterns**: weekday averages (sleep values belong to the night *before* that weekday), stress by
  hour of day, bedtime regularity and HRV after hard days are computed by the script; the AI explains
  them and suggests fixes. Hourly stress and bedtime are collected from Garmin from this version on
  (run the workflow once with `days: 56` to backfill).
- **Event spotlight** for each A race: countdown, a phase timeline (base → build → peak → taper →
  recovery, computed from the race date) with today marked, why the current phase matters, and what to
  focus on besides pace and HR (personalised by the AI, with the general checklist from the script).
- **Today** shows the prescribed session plus an **alternative** in the other main sport (ride instead
  of run, run instead of ride) with a similar stimulus.
- **⤢ Enlarge** (bottom-right of every chart) opens it nearly full screen.
- **📈 Compare data** (top bar or Data section): tick any metrics (HRV, sleep, bedtime, mood, stress,
  Body Battery, CTL/ATL/TSB, daily load, training time/distance per sport, VO₂max, race predictions, and
  every other numeric Garmin field), pick a custom date range or preset, optionally smooth (7-day average)
  or normalise (0–100 % of each series' range, to compare shapes). Each unit gets its own axis; tooltips
  show raw values and your note for that day.
- **Form tracking** (top of Coach) classifies your form from the last 4 weeks (building, fresh, maintaining,
  detraining, overreaching) using CTL change, TSB, load ratio, weekly load, HRV and sleep. An *Eat & drink* tile
  scores your Ate/Drank check-ins of the last 7 days (felt right = 100 %, too much 60, nothing healthy 40,
  too little 30, nothing 0); the coach names it as a reason for form gains or dips – it never changes the plan. The AI explains the
  trend and lists the levers for the most progress in the next days. Click a tile to jump to its chart in the
  Data section (fitness/fatigue/form/load → Fitness chart, HRV → HRV chart, sleep → Sleep, eat & drink → Mood).
- **(i) icons** open a short explanation in place; *Read more ↗* inside it links to the external source.
- **Charts** label the latest value of every line and the total of each stacked bar; the Race outlook
  panel always shows Garmin's predicted marathon/half times over the last 120 days against your goal.
- **Training calendar**: the last 10 weeks with load per day, weekly totals and planned sessions.
- **Source badges** on every panel: `GARMIN` = measured/estimated by Garmin (only averaged or summed),
  `AI` = written by the AI coach, `SCRIPT` = calculated by formulas/rules in this repo (also shown
  instead of `AI` when the rule-based fallback ran). KPI tiles use the letters G / S; hover the
  sparklines for exact daily values, with min/max at the right and the average (Ø, dashed line) at the left.
- **Mood**: tap one of the five faces (1 awful – 5 great) next to the feeling box. It is stored per day,
  shown in the *Mood · Body Battery · Stress* chart and in Compare data, and the AI relates it to your data.
- **Ate / Drank**: tap how you ate and drank today – *Nothing, Too little, Felt right, Too much, Nothing healthy* –
  a rough feeling, no calorie counting. Shown in the mood chart and in Compare data; the AI relates them to energy and recovery.
- **Planned vs done** (Coach section): the last 14 days of planned sessions against your Garmin activities
  (✓ done, ◐ partly, ✗ missed, rest), weekly completion rates and a 28-day rate. When many sessions are missed
  the AI makes the plan more realistic.
- **Season plan** (Events section): every week until the last race with its phase (base, build, peak, taper,
  race, recovery), target hours derived from your `weekly_hours` (recovery week every 4th week of base/build)
  and the hours you actually trained.
- **Training zones** (Events section): run heart-rate and pace zones and bike power / heart-rate zones,
  recalculated every update from your settings (`lthr_run`, `ftp_bike`), Garmin's lactate threshold / FTP,
  race predictions or recent best efforts. The AI uses them for workout targets.
- **Illness check**: compares the last two days with your 4-week baseline (resting heart rate up, Heart Rate
  Variability (HRV) down, breathing rate, stress, sleep score) and scans your notes for words like "fever" or
  "a cold". Elevated or high levels show a warning banner and the coach plans easy days or rest.
- **Tell the coach how you feel**: type a note such as "slept badly, left calf tight" into the box under
  today's priority and press *Update coach*. The note is encrypted with your dashboard password, a run is
  triggered in the background and a progress bar shows until the new advice is loaded (~3–8 min).
  Without `DISPATCH_TOKEN` a link to *Run workflow* on GitHub is shown instead. Reloading the page
  (or opening it while a scheduled run is busy) resumes the progress bar; brief connection problems are
  retried. If the AI fails (overloaded, quota, timeout) you get the reason, and an orange banner stays
  above the Coach section as long as the advice shown is rule-based.
- **⌚ Send to Garmin** (under Today, the alternative, each planned day and chat suggestions): a short
  run (no sync, ~1–2 min) creates the workout in Garmin Connect with the right sport, warm-up, repeats,
  recoveries and cool-down, and HR / pace / power targets parsed from the description (otherwise an HR
  band for the planned intensity), and schedules it in the Garmin calendar (past dates → today). Sync
  your watch to get it. Sending again replaces the earlier version. Supported: run, bike, swim,
  strength, mobility. Main-set targets come only from the main set; warm-up / cool-down get their own.
  Every step gets a target in the metric you chose per zone (Settings → **Workout targets**; default:
  **run** pace for zones 1-4, heart rate for zone 5; **bike** power everywhere): the value written for that
  part, else your zone band (pace from threshold pace, heart rate from lactate threshold, watts from FTP). If
  that value is unknown, the other metric is used. A **progressive main set** ("25 min zone 2, then 15 min
  zone 4", "40 min easy, then 6 x 20 sec strides with 60 sec jog") becomes one step or repeat group per
  part, in order, each with its own zone and target. Strides are faster than zone 5 (80-90 % of threshold
  pace); reps of 60 s or less always use pace / watts, as heart rate cannot react that fast.
  **Indoor rides** (title/description mentions indoor, trainer, Zwift, turbo, Rollen or ERG) also get a
  cadence target on every step: 85-95 rpm (warm-up, recoveries, cool-down, endurance/tempo/threshold),
  95-105 rpm for VO2max, 60-70 rpm for low-cadence/torque work; rpm written in the text always wins.
- **Two sessions per day** (e.g. easy run + strength) are planned as a main workout plus a *2nd session*
  and sent to Garmin as two independent workouts; combined entries like "Easy run + strength" are split
  automatically. Plan adherence counts both; the session feedback judges each activity against its own session.
- **Strength / mobility durations** use elapsed time including rests between sets (endurance: moving time).
- **Race outlook**: Garmin's prediction is labelled *If you raced today* (current fitness); the AI adds
  a separate *race-day projection* that accounts for the weeks of training left.
- **💬 Ask the coach** (bottom-right): ask situational questions such as "I cannot train today – what
  should I focus on?", "I want to do a long run instead of the planned workout" or "I cannot train
  tomorrow – what should I do today?". The question is encrypted and answered in a short run (no Garmin
  sync, ~2–4 min) using your current data and today's plan, often with concrete replacement sessions.
  The official plan and priorities are not changed; the conversation is stored (last 100) and the AI
  takes the last 7 days of it into account in the next daily update.
- **⚙ Settings** (header): all personal training information in one form - target training time per week,
  plan length, strength sessions per week, a weekly schedule (rest, long-run, long-ride, swim and gym days),
  pool / gym availability, **Bike indoor** (checked: rides are planned as indoor trainer workouts and sent to
  Garmin with cadence targets; unchecked: outdoor rides), events (name, date, sport, distance, goal time,
  priority A = main race with full taper, B = important race with short taper, C = training race without
  taper), main goals, injuries/constraints and athlete numbers (max/resting HR, LTHR, FTP, CSS, weight).
  Max HR, resting HR, LTHR, FTP and CSS have **Use from data**: the value from your Garmin data (and its source) is shown
  and used instead of a typed number.
  Saving encrypts the settings and starts a short run (no Garmin sync) that stores them and - with
  *Replan with AI now* - asks the AI for a new plan. The settings override `config/users/<login>.yaml`
  key by key (the YAML stays the default); rest days are binding for the AI and the rule-based advice.
  The more you fill in, the more precise the workout targets.
- **Race predictor** (Events section): predicted finish time per event from three sources - Garmin's race
  predictor, a Riegel formula over your best recent efforts and your threshold pace/power (triathlons: swim from
  CSS, bike from FTP, run with a fatigue factor plus transitions) - with today's time, a **race-day** time (typical
  progress of the weeks left: ~0.35 %/week for 12 weeks, then 0.15 %/week, at most 7 %), the gap to your goal and the trend.
  It also shows what is **still missing** (or your buffer) and the **perfect-training** time (every session as planned,
  recovery on point: ~0.55 %/week, then 0.25 %/week, at most 11 %) - the ceiling for this season. A chart shows your past
  predictions and both projections week by week until race day against the goal.
  The race-day time decides *ahead / on track / behind* (±2 %), and the race cards (Events) use the same verdict and range.
  **How to get back on track** (or *stay on track*) lists concrete steps with numbers and dates: threshold pace needed,
  long-run and weekly distance build-up, goal-pace work, the triathlon leg that saves the most time, plan consistency
  and - if the gap is too big - a realistic goal. The AI must build these into the plan.
- **Race-day form projection** (Events section): fitness (CTL), fatigue (ATL) and form (TSB) projected to each
  A race from the season plan's weekly hours and your typical load per hour. Target form on race day is +5 to +25;
  the card says if the taper leaves you too tired or too fresh (losing fitness).
- **Injury risk** (Health section): acute:chronic load ratio, run volume jump vs the 4 previous weeks, hard
  days in a row, long run share and shoe mileage (Garmin gear, warning at 75 % of the shoe's life, default 600 of 800 km). A red banner on top when high.
- **Swim technique** (Health section): pace per 100 m, SWOLF and strokes per length vs your earlier swims,
  CSS (critical swim speed) from a 400 m / 200 m test (Settings → Athlete; *Use from data* takes the latest
  test or estimates it) and drills for what to work on.
- **Brick sessions** (bike directly followed by a run): detected from your activities (run starting within
  30 min after a ride), with run pace off the bike vs your normal runs. The AI plans bricks in the build/peak phases
  for triathlons; *Send to Garmin* creates two workouts (bike + run) on the same day.
- **🔔 Push notifications** (Settings → *Notifications*, per device): today's focus in the morning (or after your
  daily run), injury-risk warnings, race predictor changes and a weekly summary on Mondays. Sent only between 07:00 and 21:30
  your time; each message at most once. When a run you started from the dashboard (note, settings, chat, Garmin
  workout, sync) is finished and live, you get *Coach updated* / *The coach answered* / *Workout is in Garmin* (or
  *Update failed*) at any time of day; these messages only contain generic text. **iPhone** (iOS 16.4+): Safari → Share → *Add to Home Screen*, open the
  app from the home screen, log in, then turn notifications on. **Android**: Chrome directly (installing is optional).

## Local development

```powershell
$env:DASHBOARD_PASSWORD = "demo"
.\.venv\Scripts\python -m coach.pipeline --demo --no-ai --site _site   # synthetic data
.\.venv\Scripts\python -m http.server -d _site 8000                    # open http://localhost:8000
.\.venv\Scripts\python -m pytest -q
```

Log in with `manuel` / `demo`. Pipeline options: `--user LOGIN` (default: all users; required for notes, chat and Garmin requests), `--days N` (re-sync window), `--note "..."`, `--note-enc '<envelope json>'`, `--mood 1-5`, `--chat-enc '<envelope json>'` (answer a chat question only), `--garmin-enc '<envelope json>'` (send a workout to Garmin only), `--push-enc '<envelope json>'` (subscribe/unsubscribe/test push only), `--nightly` (queue the morning push messages), `--no-ai`, `--no-sync`, `--today YYYY-MM-DD`.

## Notes and limitations

- `garminconnect` is an **unofficial** API client. Garmin changes can break it. If that happens, update the
  pinned version in `requirements.txt`. If tokens expire, re-run `garmin_login.py` (with `--user <login>` for other users).
- Training load uses Garmin's per-activity load (EPOC). Without it, the tracker falls back to Banister TRIMP from HR.
- AI suggestions do not replace medical advice. See a doctor if you have pain, illness, or cardiac symptoms.
