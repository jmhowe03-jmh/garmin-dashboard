# Training Load Ledger

A personal Garmin training dashboard: a calendar of every activity, plus
fitness, fatigue and form curves, a consistent effort score across all
sports, and the actual weather for each session.

It is one static HTML page (`index.html`) with the data baked in, so it can be
opened straight from disk or hosted free on GitHub Pages.

## How it works

```
fetch_garmin.py  →  data/activities_raw.json   (pulls from Garmin Connect)
build.py         →  data/dashboard.json        (effort scores, fitness/fatigue/form, weather)
render.py        →  index.html                 (injects the data into template.html)
```

| File | Purpose |
|---|---|
| `fetch_garmin.py` | Logs in to Garmin Connect and downloads activities, resting HR and sleep for the last `lookback_days`. |
| `build.py` | Scores every activity with TRIMP (heart-rate based, MET fallback when no HR), computes fitness (42-day) / fatigue (7-day) / form, and looks up weather from Open-Meteo (free, no key). |
| `render.py` | Writes `index.html`. Drops exact GPS coordinates so they never end up on the web. |
| `template.html` | The page design. Edit this, not `index.html`. |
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
git add index.html
git commit -m "Update dashboard"
git push
```

The site refreshes about a minute after the push.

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
  `index.html` is committed.
