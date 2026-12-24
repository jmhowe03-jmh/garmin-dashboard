# Training Load Ledger

A personal Garmin training dashboard with two pages:

- **Ledger** (`index.html`): a calendar of every activity, fitness / fatigue /
  form curves, a consistent effort score across all sports, the weather for each
  session, and **weekly totals** (Monday–Sunday) for running, cycling, hiking
  and swimming.
- **Workouts** (`workouts.html`): every run with repeats in it, found
  automatically from your lap splits (300s, 400s, 800s, 1Ks, mile, 2 mile and
  3 mile repeats, ladders, timed intervals), with a summary of each session,
  rep-by-rep splits, an outcome, and a chart of your rep pace over time.

Both are static HTML pages with the data baked in, so they open straight from
disk or can be hosted free on GitHub Pages.

## How it works

```
fetch_garmin.py  →  data/activities_raw.json, data/laps.json   (pulls from Garmin Connect)
build.py         →  data/dashboard.json     (effort, fitness/fatigue/form, weather, weekly totals, workouts)
render.py        →  index.html, workouts.html
```

| File | Purpose |
|---|---|
| `fetch_garmin.py` | Logs in to Garmin Connect and downloads activities, lap splits for every run, resting HR and sleep for the last `lookback_days`. Laps are cached, so only new runs are fetched. |
| `build.py` | Scores every activity with TRIMP (heart-rate based, MET fallback when no HR), computes fitness (42-day) / fatigue (7-day) / form, and looks up weather from Open-Meteo (free, no key). |
| `workouts.py` | Finds repeat workouts in the lap data and writes their summaries. Used by `build.py`. |
| `render.py` | Writes `index.html` and `workouts.html`. Drops exact GPS coordinates so they never end up on the web. |
| `template.html` | Ledger page design, and the shared stylesheet for both pages. Edit this, not `index.html`. |
| `workouts_template.html` | Workouts page design. Edit this, not `workouts.html`. |
| `config.json` | Your settings (see below). |

## Setup (one time)

Requires Python 3.9+.

```bash
cd ~/Documents/garmin-dashboard
python3 -m pip install -r requirements.txt
```

### Settings: `config.json`

| Key | Meaning |
|---|---|
| `hr_rest` | Resting heart rate. Used if Garmin doesn't report one. |
| `hr_max` | Max heart rate. Leave `null` to estimate it from your activities. |
| `age` | Optional; used for the max-HR estimate. |
| `trimp_coefficient` | 1.92 for men, 1.67 for women (standard Banister values). |
| `units` | `imperial` |
| `lookback_days` | How much history to pull (default 180). |
| `ctl_days` / `atl_days` | Fitness / fatigue time constants (42 / 7). |

## Updating the dashboard

```bash
python3 fetch_garmin.py   # first run asks for Garmin email, password and 2FA code
python3 build.py
python3 render.py
```

Then open `index.html` in a browser to check it.

The first `fetch_garmin.py` run saves a login token in `cache/garth/` so later
runs don't prompt. Your password is never saved. If the token expires, the
script will just ask you to log in again.

To publish the update to GitHub Pages:

```bash
git add index.html workouts.html
git commit -m "Update dashboard"
git push
```

The site refreshes about a minute after the push.

## How workouts are detected

Workout detection only works if your watch saves a lap for each rep. Pressing
the lap button at the start and end of every rep does this, and so does a
structured workout on the watch. Auto-lap every mile is fine for warm-ups:
those laps merge back together.

For each run:

1. **Work laps** are laps run within about 12% of the session's fastest pace
   (adjusted slightly for distance, so 400s and miles in one session both count).
2. Back-to-back work laps **merge into one rep** unless a recovery separates
   them: a jog at least 15% slower, or a stop. So a 2-mile rep split by
   auto-lap stays one rep, and steady marathon-pace miles stay one long effort
   instead of being counted as "mile repeats".
3. Each rep is matched to a **standard distance** (200m, 300m, 400m, 500m, 600m,
   800m, 1K, 1200m, 1500m, mile, 2K, 3K, 2 mile, 3 mile, 5K; within 5% or
   25 m), or failing that a **standard time** (1:00 to 20:00).
4. The run is flagged when it has **2+ reps of one distance, or 3+ reps
   in total** (ladders). The reps must add up to at least 1500 m and average at
   least 10% faster than the run's easy laps.

Outcomes compare the first third of reps with the last third:
**Negative split** (2%+ faster), **Slight fade** (2–4% slower), **Faded** (4%+
slower). Otherwise **Locked in** (all reps within 3%), **Steady** (within 6%)
or **Uneven**. Ladders, which have no repeated distance, show **Completed**.

To tune the thresholds, edit the constants at the top of `workouts.py`, then
run `build.py` and `render.py`.

## Hosting on GitHub Pages

1. **Create the repo.** On github.com, click **New repository**. Name it
   (e.g. `garmin-dashboard`). Don't add a README, .gitignore or license; this
   folder already has them.
2. **Push this folder.** Copy the repo URL GitHub shows you, then:
   ```bash
   cd ~/Documents/garmin-dashboard
   git remote add origin https://github.com/<your-username>/garmin-dashboard.git
   git push -u origin main
   ```
3. **Turn on Pages.** In the repo: **Settings → Pages → Build and deployment**,
   set **Source** to *Deploy from a branch*, **Branch** to `main` and folder
   `/ (root)`, then **Save**.
4. After a minute or two the site is live at
   `https://<your-username>.github.io/garmin-dashboard/`.

### Privacy: read this before you push

- **The site is public.** On a free GitHub account, Pages only works on public
  repos, and anyone with the URL can see the page. That includes activity
  names, dates, times, heart rate, sleep and city-level locations.
- **Never committed** (see `.gitignore`):
  - `cache/`, which holds your Garmin login token (anyone with it can access
    your account)
  - `data/`, which holds the raw export with exact GPS coordinates
- `render.py` removes latitude and longitude from `index.html`.
- If you'd rather keep it private, skip Pages and just open `index.html`
  locally, or make the repo private (Pages on a private repo needs a paid
  GitHub plan).

## Troubleshooting

- **Login fails or keeps asking for 2FA:** delete `cache/garth/` and run
  `fetch_garmin.py` again.
- **`ModuleNotFoundError: garminconnect`:** run
  `python3 -m pip install -r requirements.txt` using the same `python3` you run
  the scripts with.
- **Banner says SAMPLE DATA:** `data/activities_raw.json` is synthetic. Run
  `fetch_garmin.py` to pull your real activities.
- **Site shows a 404:** check that Pages is set to `main` / `(root)` and that
  `index.html` and `workouts.html` are committed.
- **A workout isn't detected:** check that it has a lap for each rep in Garmin
  Connect. If every rep is one long lap, there's nothing to split on.
