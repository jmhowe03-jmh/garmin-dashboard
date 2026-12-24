"""Turn data/activities_raw.json into data/dashboard.json.

Adds three things the raw Garmin export doesn't give you:
  1. a consistent effort score (TRIMP) across every activity, so the
     training-load curve doesn't jump when a device omits its own number
  2. fitness / fatigue / form from exponentially weighted daily load
  3. actual weather at the time and place of each activity (Open-Meteo)
"""
import json
import math
import os
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from urllib.parse import urlencode
from urllib.request import urlopen

import workouts

BASE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(BASE, "data", "activities_raw.json")
OUT = os.path.join(BASE, "data", "dashboard.json")
WCACHE = os.path.join(BASE, "cache", "weather.json")
LAPS = os.path.join(BASE, "data", "laps.json")
CONFIG = os.path.join(BASE, "config.json")

WEATHER_CODES = {
    0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Rime fog", 51: "Light drizzle", 53: "Drizzle",
    55: "Heavy drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle",
    61: "Light rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain",
    67: "Freezing rain", 71: "Light snow", 73: "Snow", 75: "Heavy snow",
    77: "Snow grains", 80: "Light showers", 81: "Showers",
    82: "Violent showers", 85: "Snow showers", 86: "Snow showers",
    95: "Thunderstorm", 96: "Thunderstorm w/ hail", 99: "Thunderstorm w/ hail",
}

# Rough MET-based effort for activities that recorded no heart rate at all.
MET_FALLBACK = {
    "running": 9.0, "trail_running": 10.0, "treadmill_running": 8.5,
    "cycling": 7.5, "road_biking": 8.0, "mountain_biking": 8.5,
    "indoor_cycling": 7.0, "virtual_ride": 7.5,
    "lap_swimming": 7.0, "open_water_swimming": 8.0,
    "strength_training": 4.5, "indoor_climbing": 7.0, "rock_climbing": 8.0,
    "hiking": 6.0, "walking": 3.5, "yoga": 2.5, "pilates": 3.0,
    "rowing": 7.0, "indoor_rowing": 7.0, "elliptical": 5.0,
}


def load_json(path, default=None):
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return default


# ---------------------------------------------------------------- weather

def fetch_weather(lat, lon, day, hour):
    """Hourly conditions at an activity's start. Archive lags ~5 days, so
    recent sessions come from the forecast endpoint's past_days window."""
    days_ago = (date.today() - date.fromisoformat(day)).days
    hourly = "temperature_2m,apparent_temperature,relative_humidity_2m,precipitation,wind_speed_10m,weather_code"
    if days_ago > 7:
        url = "https://archive-api.open-meteo.com/v1/archive?" + urlencode({
            "latitude": round(lat, 3), "longitude": round(lon, 3),
            "start_date": day, "end_date": day,
            "hourly": hourly, "timezone": "auto",
            "temperature_unit": "fahrenheit", "wind_speed_unit": "mph",
            "precipitation_unit": "inch",
        })
    else:
        url = "https://api.open-meteo.com/v1/forecast?" + urlencode({
            "latitude": round(lat, 3), "longitude": round(lon, 3),
            "hourly": hourly, "past_days": min(max(days_ago + 1, 1), 92),
            "forecast_days": 1, "timezone": "auto",
            "temperature_unit": "fahrenheit", "wind_speed_unit": "mph",
            "precipitation_unit": "inch",
        })

    with urlopen(url, timeout=30) as r:
        payload = json.load(r)

    h = payload.get("hourly") or {}
    stamps = h.get("time") or []
    target = f"{day}T{hour:02d}:00"
    if target in stamps:
        i = stamps.index(target)
    else:
        matches = [n for n, t in enumerate(stamps) if t.startswith(day)]
        if not matches:
            return None
        i = matches[min(hour, len(matches) - 1)]

    def at(key):
        vals = h.get(key) or []
        return vals[i] if i < len(vals) else None

    code = at("weather_code")
    return {
        "temp_f": at("temperature_2m"),
        "feels_like_f": at("apparent_temperature"),
        "humidity": at("relative_humidity_2m"),
        "precip_in": at("precipitation"),
        "wind_mph": at("wind_speed_10m"),
        "conditions": WEATHER_CODES.get(code, "Unknown") if code is not None else None,
    }


def attach_weather(activities):
    cache = load_json(WCACHE, {}) or {}
    misses = 0
    for a in activities:
        lat, lon = a.get("lat"), a.get("lon")
        if lat is None or lon is None:
            continue
        key = f"{round(lat,2)},{round(lon,2)},{a['date']},{a['hour']}"
        if key not in cache:
            try:
                cache[key] = fetch_weather(lat, lon, a["date"], a["hour"])
                misses += 1
                time.sleep(0.25)  # stay friendly to the free endpoint
            except Exception as e:
                print(f"  weather lookup failed for {a['date']}: {e}")
                cache[key] = None
        a["weather"] = cache.get(key)
    os.makedirs(os.path.dirname(WCACHE), exist_ok=True)
    with open(WCACHE, "w") as f:
        json.dump(cache, f)
    print(f"Weather: {misses} new lookups, {len(cache)} cached total.")


# ------------------------------------------------------------------ load

def trimp(minutes, avg_hr, hr_rest, hr_max, coeff):
    """Banister TRIMP -- weights minutes by how hard the heart was working,
    exponentially, so an hour hard counts far more than an hour easy."""
    if not minutes or not avg_hr or hr_max <= hr_rest:
        return None
    ratio = (avg_hr - hr_rest) / (hr_max - hr_rest)
    ratio = max(0.0, min(1.0, ratio))
    return round(minutes * ratio * 0.64 * math.exp(coeff * ratio), 1)


def met_load(minutes, type_key, hr_rest, hr_max, coeff):
    """No heart rate recorded. Convert the activity's typical MET cost into an
    implied heart-rate reserve, then score it on the same TRIMP curve -- so a
    watch that dropped HR doesn't distort the load series."""
    met = MET_FALLBACK.get(type_key, 5.0)
    implied_ratio = max(0.0, min(1.0, (met - 1) / 13.0))  # 14 METs ~ all-out
    implied_hr = hr_rest + implied_ratio * (hr_max - hr_rest)
    return trimp(minutes, implied_hr, hr_rest, hr_max, coeff) or 0.0


def ewma_series(daily_load, days_span, start, end):
    """Exponentially weighted average of daily load -- the standard
    fitness/fatigue model. Decay constant = days_span."""
    alpha = 1 - math.exp(-1 / days_span)
    out, value, day = {}, 0.0, start
    while day <= end:
        value = value + alpha * (daily_load.get(day.isoformat(), 0.0) - value)
        out[day.isoformat()] = round(value, 1)
        day += timedelta(days=1)
    return out


# ----------------------------------------------------------------- weeks

SPORTS = {
    "Running": {"running", "trail_running", "treadmill_running", "track_running",
                "indoor_running", "ultra_run", "street_running"},
    "Cycling": {"cycling", "road_biking", "mountain_biking", "indoor_cycling", "virtual_ride",
                "gravel_cycling", "cyclocross", "e_bike_fitness", "e_bike_mountain"},
    "Hiking": {"hiking"},
    "Swimming": {"lap_swimming", "open_water_swimming", "swimming"},
}


def weekly_totals(acts, start, end):
    """Distance, time and session count per sport for each Monday-Sunday week."""
    def monday(d):
        return d - timedelta(days=d.weekday())

    weeks = {}
    wk = monday(start)
    while wk <= end:
        weeks[wk.isoformat()] = {s: {"sessions": 0, "miles": 0.0, "minutes": 0.0, "elev_ft": 0}
                                 for s in SPORTS}
        wk += timedelta(days=7)
    for a in acts:
        sport = next((s for s, keys in SPORTS.items() if a["type"] in keys), None)
        if not sport:
            continue
        t = weeks[monday(date.fromisoformat(a["date"])).isoformat()][sport]
        t["sessions"] += 1
        t["miles"] += a["distance_mi"] or 0
        t["minutes"] += a["minutes"] or 0
        t["elev_ft"] += a["elev_gain_ft"] or 0
    for w in weeks.values():
        for t in w.values():
            t["miles"] = round(t["miles"], 2)
            t["minutes"] = round(t["minutes"], 1)
    return weeks


# ----------------------------------------------------------------- shape

def normalize(raw, cfg):
    acts = []
    for a in raw.get("activities", []):
        start = a.get("startTimeLocal") or a.get("startTimeGMT")
        if not start:
            continue
        dt = datetime.fromisoformat(start.replace("Z", ""))
        dur_s = a.get("duration") or a.get("elapsedDuration") or 0
        minutes = round(dur_s / 60, 1)
        type_key = ((a.get("activityType") or {}).get("typeKey") or "other")
        dist_m = a.get("distance") or 0

        acts.append({
            "id": str(a.get("activityId")),
            "name": a.get("activityName") or type_key.replace("_", " ").title(),
            "type": type_key,
            "date": dt.date().isoformat(),
            "hour": dt.hour,
            "start_time": dt.strftime("%-I:%M %p"),
            "minutes": minutes,
            "distance_mi": round(dist_m / 1609.34, 2) if dist_m else None,
            "elev_gain_ft": round(a["elevationGain"] * 3.28084) if a.get("elevationGain") else None,
            "avg_hr": a.get("averageHR"),
            "max_hr": a.get("maxHR"),
            "calories": a.get("calories"),
            "avg_pace_min_mi": (
                round(1609.34 / a["averageSpeed"] / 60, 2)
                if a.get("averageSpeed") else None
            ),
            "garmin_load": a.get("activityTrainingLoad"),
            "aerobic_te": a.get("aerobicTrainingEffect"),
            "anaerobic_te": a.get("anaerobicTrainingEffect"),
            "lat": a.get("startLatitude"),
            "lon": a.get("startLongitude"),
            "location": a.get("locationName"),
        })
    acts.sort(key=lambda x: (x["date"], x["hour"]))
    return acts


def resolve_hr_max(cfg, acts, raw):
    if cfg.get("hr_max"):
        return int(cfg["hr_max"]), "config"
    if cfg.get("age"):
        return int(round(211 - 0.64 * cfg["age"])), "estimated from age (Nes formula)"
    observed = [a["max_hr"] for a in acts if a.get("max_hr")]
    if observed:
        return int(max(observed)), "highest HR observed in your data"
    return 190, "generic default -- set hr_max in config.json"


def main():
    cfg = load_json(CONFIG, {})
    raw = load_json(RAW)
    if not raw:
        raise SystemExit(f"No {RAW}. Run fetch_garmin.py first.")

    acts = normalize(raw, cfg)
    print(f"Normalized {len(acts)} activities.")

    hr_rest = raw.get("profile_resting_hr") or cfg.get("hr_rest") or 50
    hr_max, hr_max_source = resolve_hr_max(cfg, acts, raw)
    coeff = cfg.get("trimp_coefficient", 1.92)
    print(f"HR model: rest {hr_rest}, max {hr_max} ({hr_max_source}).")

    for a in acts:
        score = trimp(a["minutes"], a["avg_hr"], hr_rest, hr_max, coeff)
        a["load"] = score if score is not None else met_load(
            a["minutes"], a["type"], hr_rest, hr_max, coeff)
        a["load_method"] = "trimp" if score is not None else "estimated from duration + activity type"

    attach_weather(acts)

    daily = defaultdict(float)
    for a in acts:
        daily[a["date"]] += a["load"]

    if acts:
        start = date.fromisoformat(acts[0]["date"])
        end = max(date.today(), date.fromisoformat(acts[-1]["date"]))
    else:
        start = end = date.today()

    ctl = ewma_series(daily, cfg.get("ctl_days", 42), start, end)
    atl = ewma_series(daily, cfg.get("atl_days", 7), start, end)

    days = {}
    day = start
    while day <= end:
        k = day.isoformat()
        f, g = ctl.get(k, 0), atl.get(k, 0)
        days[k] = {
            "load": round(daily.get(k, 0.0), 1),
            "fitness": f,
            "fatigue": g,
            "form": round(f - g, 1),
            "acwr": round(g / f, 2) if f > 1 else None,
            **(raw.get("wellness", {}).get(k, {})),
        }
        day += timedelta(days=1)

    weeks = weekly_totals(acts, start, end)

    found = workouts.detect_all(acts, load_json(LAPS, {}))
    by_id = {w["id"]: w for w in found}
    for a in acts:
        if a["id"] in by_id:
            a["workout"] = by_id[a["id"]]["structure"]
    print(f"Workouts: {len(found)} repeat sessions detected.")

    payload = {
        "sample": bool(raw.get("synthetic")),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "hr_model": {"rest": hr_rest, "max": hr_max, "max_source": hr_max_source},
        "range": {"start": start.isoformat(), "end": end.isoformat()},
        "activities": acts,
        "days": days,
        "weeks": weeks,
        "workouts": found,
    }
    with open(OUT, "w") as f:
        json.dump(payload, f)
    print(f"Wrote {OUT} ({os.path.getsize(OUT)/1024:.0f} KB)")
    if acts:
        last = days[max(days)]
        print(f"Today -- fitness {last['fitness']}, fatigue {last['fatigue']}, form {last['form']}")


if __name__ == "__main__":
    main()
