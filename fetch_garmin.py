"""Pull activities from Garmin Connect into data/activities_raw.json.

First run prompts for credentials and caches an OAuth token in cache/garth
so later runs are non-interactive. Credentials are never written to disk.
"""
import getpass
import json
import os
import sys
from datetime import date, timedelta

from garminconnect import Garmin

BASE = os.path.dirname(os.path.abspath(__file__))
TOKEN_DIR = os.path.join(BASE, "cache", "garth")
OUT = os.path.join(BASE, "data", "activities_raw.json")
CONFIG = os.path.join(BASE, "config.json")


def load_config():
    with open(CONFIG) as f:
        return json.load(f)


def _dump_tokens(api, path):
    """Persist the session tokens.

    garminconnect >= 0.3 keeps them on ``api.client``; older, garth-backed
    releases expose ``api.garth``.
    """
    store = getattr(api, "client", None) or getattr(api, "garth", None)
    if store is None or not hasattr(store, "dump"):
        raise RuntimeError("Cannot find a token store on this garminconnect version")
    store.dump(path)


def connect():
    """Resume a cached session, else log in interactively and cache it."""
    try:
        api = Garmin()
        api.login(TOKEN_DIR)
        print("Resumed cached Garmin session.")
        return api
    except Exception:
        pass

    print("No valid cached session -- logging in.")
    email = os.environ.get("GARMIN_EMAIL") or input("Garmin email: ").strip()
    password = os.environ.get("GARMIN_PASSWORD") or getpass.getpass("Garmin password: ")

    api = Garmin(email=email, password=password, return_on_mfa=True)
    result = api.login()
    # Newer garminconnect returns ("needs_mfa", state) when 2FA is enabled.
    if isinstance(result, tuple) and result[0] == "needs_mfa":
        code = input("MFA code sent to your email/phone: ").strip()
        api.resume_login(result[1], code)

    os.makedirs(TOKEN_DIR, exist_ok=True)
    _dump_tokens(api, TOKEN_DIR)
    print(f"Session cached in {TOKEN_DIR} -- future runs won't prompt.")
    return api


def fetch_activities(api, start, end):
    acts = api.get_activities_by_date(start.isoformat(), end.isoformat())
    print(f"Fetched {len(acts)} activities between {start} and {end}.")
    return acts


RUN_TYPES = {"running", "track_running", "treadmill_running", "trail_running", "indoor_running"}
LAPS = os.path.join(BASE, "data", "laps.json")
LAP_FIELDS = ("lapIndex", "distance", "duration", "movingDuration", "averageHR", "maxHR",
              "averageSpeed", "maxSpeed", "averageRunCadence", "elevationGain", "elevationLoss",
              "intensityType")


def fetch_laps(api, activities):
    """Lap splits for every run, used to detect interval workouts.

    Cached in data/laps.json by activity id, so only new runs cost an API call.
    Only the fields the workout detector needs are kept (no GPS).
    """
    cache = {}
    if os.path.exists(LAPS):
        with open(LAPS) as f:
            cache = json.load(f)
    new = 0
    for a in activities:
        aid = str(a.get("activityId"))
        type_key = (a.get("activityType") or {}).get("typeKey")
        if type_key not in RUN_TYPES or aid in cache:
            continue
        try:
            laps = (api.get_activity_splits(aid) or {}).get("lapDTOs") or []
        except Exception as e:
            print(f"  laps for {aid} failed: {e}")
            continue
        cache[aid] = [{k: l.get(k) for k in LAP_FIELDS} for l in laps]
        new += 1
    os.makedirs(os.path.dirname(LAPS), exist_ok=True)
    with open(LAPS, "w") as f:
        json.dump(cache, f)
    print(f"Laps: {new} new runs fetched, {len(cache)} cached total.")


def fetch_daily_wellness(api, start, end):
    """Resting HR and sleep per day -- context for how a session felt."""
    wellness = {}
    day = start
    while day <= end:
        key = day.isoformat()
        entry = {}
        try:
            rhr = api.get_rhr_day(key)
            metrics = (rhr or {}).get("allMetrics", {}).get("metricsMap", {})
            series = metrics.get("WELLNESS_RESTING_HEART_RATE") or []
            if series and series[0].get("value") is not None:
                entry["resting_hr"] = series[0]["value"]
        except Exception:
            pass
        try:
            sleep = api.get_sleep_data(key) or {}
            daily = sleep.get("dailySleepDTO") or {}
            secs = daily.get("sleepTimeSeconds")
            if secs:
                entry["sleep_hours"] = round(secs / 3600, 2)
            if daily.get("sleepScores", {}).get("overall", {}).get("value") is not None:
                entry["sleep_score"] = daily["sleepScores"]["overall"]["value"]
        except Exception:
            pass
        if entry:
            wellness[key] = entry
        day += timedelta(days=1)
    print(f"Collected wellness for {len(wellness)} days.")
    return wellness


def main():
    cfg = load_config()
    days = int(cfg.get("lookback_days", 180))
    end = date.today()
    start = end - timedelta(days=days)

    api = connect()
    activities = fetch_activities(api, start, end)
    fetch_laps(api, activities)
    wellness = fetch_daily_wellness(api, start, end)

    profile = {}
    try:
        profile = api.get_user_summary(end.isoformat()) or {}
    except Exception:
        pass

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(
            {
                "fetched_at": end.isoformat(),
                "range": {"start": start.isoformat(), "end": end.isoformat()},
                "activities": activities,
                "wellness": wellness,
                "profile_resting_hr": profile.get("restingHeartRate"),
            },
            f,
        )
    print(f"Wrote {OUT} ({os.path.getsize(OUT) / 1024:.0f} KB)")


if __name__ == "__main__":
    sys.exit(main())
