"""Detect repeat workouts (400s, 800s, mile repeats, ladders...) from lap data.

The idea, per run:
  1. Work laps: laps run near the session's fastest pace. Paces are compared
     after a small distance correction (longer reps are naturally a bit
     slower), so 400s, 800s and miles in one session all count as work.
  2. Efforts: consecutive work laps merge into one effort unless a real
     recovery separates them (a jog clearly slower than the work, or a
     stop). So an auto-lapped 2-mile rep is one effort, and steady
     marathon-pace miles with no recovery are one long effort, not repeats.
  3. Each effort is matched to a standard distance (300m ... 3 mile), or
     failing that, a standard duration (1:00 ... 20:00).
  4. A run is a workout if it has at least 2 matched efforts of the same
     distance, or at least 3 matched efforts in total (ladders / mixed).
"""
import statistics as st

STANDARD_DISTANCES = [  # (label, metres)
    ("200m", 200), ("300m", 300), ("400m", 400), ("500m", 500), ("600m", 600),
    ("800m", 800), ("1K", 1000), ("1200m", 1200), ("1500m", 1500),
    ("Mile", 1609.34), ("2K", 2000), ("3K", 3000), ("2 Mile", 3218.69),
    ("3 Mile", 4828.03), ("5K", 5000),
]
STANDARD_DURATIONS = [60, 90, 120, 180, 240, 300, 360, 480, 600, 720, 900, 1200]

MIN_WORK_LAP_M = 180        # shorter laps are never work on their own
WORK_BAND = 1.12            # within 12% of the session's reference pace
RECOVERY_RATIO = 1.15       # recovery must be >=15% slower than the work around it
MIN_GAP_VS_EASY = 0.90      # work must be >=10% faster than warm-up / cool-down
RIEGEL = 0.06
MIN_WORK_TOTAL_M = 1500     # less total work than this is strides, not a session
METERS_PER_MILE = 1609.34


def _norm(pace, dist):
    """Pace adjusted to a 1 km-equivalent so different rep lengths compare."""
    return pace / ((dist / 1000) ** RIEGEL)


def _match_distance(d):
    best = min(STANDARD_DISTANCES, key=lambda s: abs(s[1] - d))
    tol = max(25, 0.05 * best[1])
    return best if abs(best[1] - d) <= tol else None


def _match_duration(t):
    best = min(STANDARD_DURATIONS, key=lambda s: abs(s - t))
    return best if abs(best - t) <= max(3, 0.025 * best) else None


def fmt_time(s):
    s = int(round(s))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def _clean(laps):
    out = []
    for i, l in enumerate(laps):
        d, t = l.get("distance") or 0, l.get("duration") or 0
        if t <= 0:
            continue
        out.append({"i": i, "d": d, "t": t, "hr": l.get("averageHR"), "max_hr": l.get("maxHR"),
                    "pace": t / d if d > 0 else float("inf")})
    return out


def _efforts(laps):
    """Split laps into work efforts separated by recoveries."""
    big = [l for l in laps if l["d"] >= MIN_WORK_LAP_M]
    if len(big) < 2:
        return [], []
    norms = sorted(_norm(l["pace"], l["d"]) for l in big)
    ref = norms[1]  # 2nd fastest: one sprinted stride can't set the bar
    for l in laps:
        l["work"] = l["d"] >= MIN_WORK_LAP_M and _norm(l["pace"], l["d"]) <= WORK_BAND * ref

    efforts, cur, between = [], None, []
    for l in laps:
        if not l["work"]:
            between.append(l)
            continue
        if cur is not None:
            gap_d = sum(b["d"] for b in between)
            gap_t = sum(b["t"] for b in between)
            work_pace = (cur["laps"][-1]["pace"] + l["pace"]) / 2
            stopped = gap_t >= 20 and gap_d < 60
            recovered = gap_t > 0 and (stopped or (gap_d > 0 and gap_t / gap_d >= RECOVERY_RATIO * work_pace))
            if not recovered:
                cur["laps"].extend(between + [l])
                between = []
                continue
            cur["recovery_after"] = {"t": gap_t, "d": gap_d}
            efforts.append(cur)
        cur = {"laps": [l]}
        between = []
    if cur:
        efforts.append(cur)
    for e in efforts:
        e["d"] = sum(x["d"] for x in e["laps"])
        e["t"] = sum(x["t"] for x in e["laps"])
        hrs = [(x["hr"], x["t"]) for x in e["laps"] if x["hr"]]
        e["hr"] = round(sum(h * t for h, t in hrs) / sum(t for _, t in hrs)) if hrs else None
        e["max_hr"] = max((x["max_hr"] for x in e["laps"] if x["max_hr"]), default=None)
        e["first"], e["last"] = e["laps"][0]["i"], e["laps"][-1]["i"]
    easy = [l for l in laps if not l["work"] and l["d"] >= 400]
    return efforts, easy


def _label_efforts(efforts):
    for e in efforts:
        m = _match_distance(e["d"])
        if m:
            e["label"], e["std_m"], e["kind"] = m[0], m[1], "distance"
            continue
        t = _match_duration(e["t"])
        e["label"], e["std_m"], e["kind"] = (fmt_time(t), None, "time") if t else (None, None, None)


def _structure(reps):
    """'6×400m', '3×800m + 6×400m', 'Mile + 1200m + 800m + 400m'."""
    parts, i = [], 0
    while i < len(reps):
        j = i
        while j + 1 < len(reps) and reps[j + 1]["label"] == reps[i]["label"]:
            j += 1
        n = j - i + 1
        parts.append(f"{n}×{reps[i]['label']}" if n > 1 else reps[i]["label"])
        i = j + 1
    return " + ".join(parts)


def _category(reps):
    labels = {r["label"] for r in reps}
    if len(labels) > 1:
        return "Ladder / mixed"
    r = reps[0]
    if r["kind"] == "time":
        return "Timed intervals"
    m = r["std_m"]
    if m <= 600:
        return "Short reps"
    if m <= 1200:
        return "Middle reps"
    return "Long reps"


def _trend(times):
    """Compare the first third of reps to the last third."""
    if len(times) < 3:
        return 0.0
    k = max(1, len(times) // 3)
    a, b = st.mean(times[:k]), st.mean(times[-k:])
    return (b - a) / a


def _outcome(groups):
    main = max(groups, key=lambda g: g["count"] * (g["std_m"] or 1))
    if main["count"] < 2:
        return "Completed", "s-ok"
    spread, trend = main["spread_pct"], main["trend_pct"]
    if trend <= -0.02:
        return "Negative split", "s-fresh"
    if trend >= 0.04:
        return "Faded", "s-bad"
    if trend >= 0.02:
        return "Slight fade", "s-warn"
    if spread <= 3.0:
        return "Locked in", "s-fresh"
    if spread <= 6.0:
        return "Steady", "s-ok"
    return "Uneven", "s-warn"


def _mile_pace(seconds, meters):
    return seconds / meters * METERS_PER_MILE / 60 if meters else None


def detect(activity, laps):
    """Return a workout dict for one activity, or None."""
    laps = _clean(laps)
    if len(laps) < 3:
        return None
    efforts, easy = _efforts(laps)
    _label_efforts(efforts)
    reps = [e for e in efforts if e["label"]]
    if not reps:
        return None
    counts = {}
    for r in reps:
        counts[r["label"]] = counts.get(r["label"], 0) + 1
    if max(counts.values()) < 2 and len(reps) < 3:
        return None
    # timed reps only count when there are at least 2 of the same length
    reps = [r for r in reps if r["kind"] == "distance" or counts[r["label"]] >= 2]
    if len(reps) < 2 or sum(r["d"] for r in reps) < MIN_WORK_TOTAL_M:
        return None

    work_pace = sum(r["t"] for r in reps) / sum(r["d"] for r in reps)
    if easy:
        easy_pace = sum(l["t"] for l in easy) / sum(l["d"] for l in easy)
        if work_pace > MIN_GAP_VS_EASY * easy_pace:
            return None
    else:
        easy_pace = None

    groups = []
    for label in dict.fromkeys(r["label"] for r in reps):
        g = [r for r in reps if r["label"] == label]
        times = [r["t"] for r in g]
        hrs = [r["hr"] for r in g if r["hr"]]
        recs = [r["recovery_after"]["t"] for r in g if "recovery_after" in r]
        mean_t = st.mean(times)
        groups.append({
            "label": label, "std_m": g[0]["std_m"], "kind": g[0]["kind"], "count": len(g),
            "avg_s": round(mean_t, 1), "best_s": round(min(times), 1), "worst_s": round(max(times), 1),
            "avg_dist_m": round(st.mean(r["d"] for r in g)),
            "avg_pace": round(_mile_pace(sum(times), sum(r["d"] for r in g)), 3),
            "spread_pct": round((max(times) - min(times)) / mean_t * 100, 1),
            "trend_pct": round(_trend(times), 4),
            "hr_first": g[0]["hr"], "hr_last": g[-1]["hr"],
            "avg_hr": round(st.mean(hrs)) if hrs else None,
            "avg_recovery_s": round(st.mean(recs)) if recs else None,
        })

    rep_rows = []
    for n, r in enumerate(reps, 1):
        rec = r.get("recovery_after") if r is not reps[-1] else None
        rep_rows.append({
            "n": n, "label": r["label"], "dist_m": round(r["d"]), "time_s": round(r["t"], 1),
            "pace": round(_mile_pace(r["t"], r["d"]), 3), "hr": r["hr"], "max_hr": r["max_hr"],
            "recovery_s": round(rec["t"]) if rec else None,
            "recovery_m": round(rec["d"]) if rec else None,
            "recovery_kind": (None if not rec else
                              "standing" if rec["d"] < 60 else
                              "walk" if rec["t"] / max(rec["d"], 1) > 0.56 else "jog"),
        })

    total_d = sum(l["d"] for l in laps)
    first_i, last_i = reps[0]["first"], reps[-1]["last"]
    warm = sum(l["d"] for l in laps if l["i"] < first_i)
    cool = sum(l["d"] for l in laps if l["i"] > last_i)
    work_d = sum(r["d"] for r in reps)
    work_t = sum(r["t"] for r in reps)
    rec_t = sum(x["recovery_s"] or 0 for x in rep_rows)
    label, cls = _outcome(groups)

    return {
        "id": activity["id"], "date": activity["date"], "start_time": activity["start_time"],
        "name": activity["name"], "type": activity["type"], "location": activity.get("location"),
        "structure": _structure(reps), "category": _category(reps),
        "outcome": label, "outcome_class": cls,
        "reps": rep_rows, "groups": groups,
        "work_m": round(work_d), "work_s": round(work_t), "recovery_s": rec_t,
        "work_rest": round(work_t / rec_t, 2) if rec_t else None,
        "work_pace": round(_mile_pace(work_t, work_d), 3),
        "easy_pace": round(easy_pace * METERS_PER_MILE / 60, 3) if easy_pace else None,
        "warmup_m": round(warm), "cooldown_m": round(cool), "total_m": round(total_d),
        "minutes": activity.get("minutes"), "load": activity.get("load"),
        "avg_hr": activity.get("avg_hr"), "max_hr": activity.get("max_hr"),
        "weather": activity.get("weather"),
    }


def _compare(workouts):
    """For each workout's main rep group, compare with the previous session of
    the same rep and with the best one on record before it."""
    history = {}
    for w in sorted(workouts, key=lambda w: (w["date"], w["start_time"])):
        main = max(w["groups"], key=lambda g: g["count"] * (g["std_m"] or 1))
        w["main_label"] = main["label"]
        w["vs_last"], w["is_best"], w["history_count"] = None, False, 0
        if main["count"] < 2:   # a one-off rep in a ladder isn't comparable
            continue
        prev = history.get(main["label"], [])
        if prev:
            last = prev[-1]
            best = min(prev, key=lambda p: p["avg_s"])
            w["vs_last"] = {"date": last["date"], "structure": last["structure"],
                            "delta_s": round(main["avg_s"] - last["avg_s"], 1)}
            w["best_before_s"] = best["avg_s"]
            w["is_best"] = main["avg_s"] < best["avg_s"]
        w["history_count"] = len(prev)
        prev.append({"date": w["date"], "structure": w["structure"], "avg_s": main["avg_s"]})
        history[main["label"]] = prev


def summarize(w):
    """One or two plain sentences describing the session."""
    main = max(w["groups"], key=lambda g: g["count"] * (g["std_m"] or 1))
    p = main["avg_pace"]
    pace = f"{int(p)}:{round(p % 1 * 60):02d}/mi"
    if main["count"] < 2:  # ladder of one-off reps
        wp = w["work_pace"]
        rec = f", with {fmt_time(w['recovery_s'])} of recovery in total" if w["recovery_s"] else ""
        return (f"Ladder: {w['structure']}. {w['work_m'] / METERS_PER_MILE:.1f} mi of work "
                f"at {int(wp)}:{round(wp % 1 * 60):02d}/mi on average{rec}.")
    s = [f"{w['structure']} with {main['label']} reps averaging {fmt_time(main['avg_s'])} ({pace})"]
    if main["count"] >= 2 and main["worst_s"] - main["best_s"] < 1.5:
        s[0] += ", every rep within a second of the others."
    elif main["count"] >= 2:
        s[0] += f", {fmt_time(main['best_s'])} fastest to {fmt_time(main['worst_s'])} slowest."
    else:
        s[0] += "."
    t = main["trend_pct"]
    if main["count"] >= 3:
        if t <= -0.02:
            s.append(f"Finished {abs(t) * 100:.0f}% faster than you started.")
        elif t >= 0.02:
            s.append(f"The last reps were {t * 100:.0f}% slower than the first.")
        else:
            s.append("Held pace from first rep to last.")
    if main["hr_first"] and main["hr_last"] and main["count"] >= 3:
        s.append(f"Heart rate went {main['hr_first']} → {main['hr_last']} bpm.")
    if w.get("vs_last"):
        d = w["vs_last"]["delta_s"]
        if abs(d) < 1:
            s.append(f"Same {main['label']} pace as last time.")
        else:
            s.append(f"{abs(d):.0f}s per rep {'faster' if d < 0 else 'slower'} than your last {main['label']} session.")
    if w.get("is_best"):
        s.append(f"Fastest average {main['label']} on record.")
    return " ".join(s)


def detect_all(activities, laps_by_id):
    out = []
    for a in activities:
        laps = laps_by_id.get(a["id"])
        if not laps:
            continue
        w = detect(a, laps)
        if w:
            out.append(w)
    _compare(out)
    for w in out:
        w["summary"] = summarize(w)
    out.sort(key=lambda w: (w["date"], w["start_time"]), reverse=True)
    return out
