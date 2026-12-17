"""Training-load and recovery analytics. Pure functions - no I/O."""

from __future__ import annotations

import math
from datetime import date, timedelta
from statistics import mean
from typing import Any, Iterable

from .garmin_workout import target_prefs
from .settings import normalize_availability

SPORTS = ("run", "bike", "swim", "strength", "other")

CTL_DAYS = 42
ATL_DAYS = 7


def classify_sport(type_key: str | None) -> str:
    key = (type_key or "").lower()
    if "swim" in key:
        return "swim"
    if "run" in key:
        return "run"
    if any(k in key for k in ("cycl", "bik", "ride", "spinning")):
        return "bike"
    if any(k in key for k in ("strength", "hiit", "pilates", "yoga", "fitness_equipment")):
        return "strength"
    return "other"


def parse_hms(value: str | None) -> int | None:
    if not value:
        return None
    parts = [int(p) for p in str(value).split(":")]
    seconds = 0
    for p in parts:
        seconds = seconds * 60 + p
    return seconds


def fmt_hms(seconds: float | None) -> str | None:
    if seconds is None:
        return None
    seconds = int(round(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _avg(values: Iterable[Any]) -> float | None:
    vals = [float(v) for v in values if isinstance(v, (int, float))]
    return round(mean(vals), 1) if vals else None


def _window(daily: dict[str, dict], today: date, start_offset: int, days: int, key: str) -> float | None:
    """Mean of `key` over [today-start_offset-days+1, today-start_offset]."""
    end = today - timedelta(days=start_offset)
    return _avg(daily.get((end - timedelta(days=i)).isoformat(), {}).get(key) for i in range(days))


# ---------------------------------------------------------------- heart rate


def estimate_max_hr(config_max: int | None, activities: Iterable[dict], birth_year: int | None, today: date) -> int:
    if config_max:
        return int(config_max)
    observed = [a["max_hr"] for a in activities if a.get("max_hr")]
    if observed:
        return int(max(observed))
    if birth_year:
        return int(208 - 0.7 * (today.year - birth_year))
    return 190


def estimate_resting_hr(config_rest: int | None, daily: dict[str, dict], today: date) -> int:
    if config_rest:
        return int(config_rest)
    rhr = _window(daily, today, 0, 28, "rhr")
    return int(rhr) if rhr else 55


# ---------------------------------------------------------------- load


def trimp(duration_min: float, avg_hr: float, rest_hr: float, max_hr: float, sex: str = "male") -> float:
    """Banister TRIMP - fallback when Garmin provides no training load."""
    if max_hr <= rest_hr:
        return 0.0
    hrr = max(0.0, min(1.0, (avg_hr - rest_hr) / (max_hr - rest_hr)))
    a, b = (0.86, 1.67) if sex == "female" else (0.64, 1.92)
    return duration_min * hrr * a * math.exp(b * hrr)


def activity_load(act: dict, rest_hr: float, max_hr: float, sex: str = "male") -> float:
    if act.get("training_load"):
        return float(act["training_load"])
    if act.get("avg_hr") and act.get("duration_min"):
        return trimp(act["duration_min"], act["avg_hr"], rest_hr, max_hr, sex)
    # No HR (e.g. swim without strap): rough RPE-ish estimate, 0.8 load/min
    return 0.8 * float(act.get("duration_min") or 0)


def daily_loads(activities: Iterable[dict], rest_hr: float, max_hr: float, sex: str = "male") -> dict[str, float]:
    loads: dict[str, float] = {}
    for act in activities:
        if act.get("date"):
            loads[act["date"]] = loads.get(act["date"], 0.0) + activity_load(act, rest_hr, max_hr, sex)
    return loads


def fitness_series(loads: dict[str, float], start: date, end: date) -> list[dict[str, Any]]:
    """Exponentially weighted CTL (fitness), ATL (fatigue) and TSB (form = yesterday's CTL - ATL)."""
    ctl = atl = 0.0
    out = []
    day = start
    while day <= end:
        load = loads.get(day.isoformat(), 0.0)
        tsb = ctl - atl
        ctl += (load - ctl) / CTL_DAYS
        atl += (load - atl) / ATL_DAYS
        out.append({"date": day.isoformat(), "load": round(load, 1), "ctl": round(ctl, 1), "atl": round(atl, 1), "tsb": round(tsb, 1)})
        day += timedelta(days=1)
    return out


# ---------------------------------------------------------------- volume


def week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def weekly_volume(activities: Iterable[dict], today: date, weeks: int = 12) -> list[dict[str, Any]]:
    first = week_start(today) - timedelta(weeks=weeks - 1)
    buckets = {
        (first + timedelta(weeks=i)).isoformat(): {s: {"hours": 0.0, "km": 0.0, "count": 0} for s in SPORTS}
        for i in range(weeks)
    }
    for act in activities:
        if not act.get("date"):
            continue
        wk = week_start(date.fromisoformat(act["date"])).isoformat()
        if wk not in buckets:
            continue
        b = buckets[wk][act.get("sport", "other")]
        b["hours"] += (act.get("duration_min") or 0) / 60
        b["km"] += act.get("distance_km") or 0
        b["count"] += 1
    out = []
    for wk, sports in buckets.items():
        row: dict[str, Any] = {"week": wk}
        for s, v in sports.items():
            row[s] = {"hours": round(v["hours"], 2), "km": round(v["km"], 1), "count": v["count"]}
        row["total_hours"] = round(sum(v["hours"] for v in sports.values()), 2)
        out.append(row)
    return out


# ---------------------------------------------------------------- recovery


def recovery_trends(daily: dict[str, dict], today: date) -> dict[str, Any]:
    keys = ("hrv", "rhr", "sleep_h", "sleep_score", "stress_avg", "bb_high", "readiness")
    trends = {k: {"d7": _window(daily, today, 0, 7, k), "d28": _window(daily, today, 0, 28, k)} for k in keys}
    flags = []
    hrv, rhr, sleep = trends["hrv"], trends["rhr"], trends["sleep_h"]
    if hrv["d7"] and hrv["d28"] and hrv["d7"] < hrv["d28"] * 0.93:
        flags.append(f"Heart Rate Variability (HRV) 7-day avg {hrv['d7']} ms is >7% below 28-day baseline {hrv['d28']} ms")
    if rhr["d7"] and rhr["d28"] and rhr["d7"] > rhr["d28"] + 3:
        flags.append(f"Resting heart rate (RHR) 7-day avg {rhr['d7']} bpm is elevated vs baseline {rhr['d28']} bpm")
    if sleep["d7"] is not None and sleep["d7"] < 7:
        flags.append(f"Average sleep only {sleep['d7']} h over the last 7 days")
    last = daily.get(today.isoformat()) or daily.get((today - timedelta(days=1)).isoformat()) or {}
    if last.get("hrv_status") in ("LOW", "UNBALANCED", "POOR"):
        flags.append(f"Garmin Heart Rate Variability (HRV) status: {last['hrv_status']}")
    return {"metrics": trends, "flags": flags}


# ---------------------------------------------------------------- events


TRI_DISTANCES = {"70.3", "140.6", "ironman", "olympic", "sprint", "half-ironman"}
# phase -> (weeks before race where the phase starts, label). Taper length depends on the discipline.
PHASE_ORDER = ["base", "build", "race-specific / peak", "taper", "race", "post-race recovery"]

PHASE_GUIDE: dict[str, dict[str, Any]] = {
    "base": {
        "goal": "Build the aerobic engine, durability and robustness for the harder blocks later.",
        "benefit": "More mitochondria and capillaries, a higher fat-burning rate and stronger tendons and bones. "
                   "Everything you add later sits on top of this, and a wider base means more training you can absorb "
                   "without getting injured.",
        "focus": {
            "all": ["Heavy strength training 2x/week (squats, deadlifts, calf raises, single-leg work)",
                    "Mobility and running drills (hips, ankles, thoracic spine)",
                    "Consistent sleep schedule; 7.5-9 h is when adaptation happens",
                    "Reach race weight slowly through diet quality, not deficits on training days"],
            "run": ["Strides 2x/week to keep running economy", "Gradual long-run growth (max +10%/week)"],
            "tri": ["Swim technique: 2-3 short frequent sessions with drills beat one long swim",
                    "Bike fit check before volume grows", "Indoor-trainer routine and cadence work (85-95 rpm)"],
        },
    },
    "build": {
        "goal": "Raise threshold and VO2max while volume keeps growing.",
        "benefit": "Lactate threshold rises, so the race pace you can hold costs less. Your body learns to clear "
                   "lactate and you get used to sustained discomfort.",
        "focus": {
            "all": ["Keep strength at 1-2x/week, lower reps, more power (jumps, hill sprints)",
                    "Train the gut: 60-90 g carbs/h on long sessions",
                    "Recovery weeks every 3rd-4th week; protect sleep after key sessions",
                    "Protein around 1.6-2.0 g/kg spread across the day"],
            "run": ["Hill reps for running power and economy", "Shoe rotation: pick and test the race shoe"],
            "tri": ["Brick sessions (bike then run) every 1-2 weeks", "Open-water skills: sighting, drafting, wetsuit",
                    "Aero position: build time in the bars"],
        },
    },
    "race-specific / peak": {
        "goal": "Make race pace and race fuelling routine; this is when you get specific.",
        "benefit": "Race-specific long sessions train the exact energy systems, muscles and fuelling you will use "
                   "on race day, and build the confidence that the goal pace is sustainable.",
        "focus": {
            "all": ["Rehearse race-day nutrition exactly (products, timing, fluid, sodium)",
                    "Race-kit dress rehearsal: shoes, clothing, gels, no new items after this",
                    "Mental: pacing plan, cue words, visualisation of the hard km",
                    "Strength down to 1 maintenance session/week"],
            "run": ["Long runs with marathon-pace blocks (e.g. 3x5 km at MP)", "Study the course (elevation, aid stations)"],
            "tri": ["Race-simulation bricks at 70.3 power/pace", "Transition practice (T1/T2) and race-morning routine",
                    "Heat acclimatisation if the race could be hot"],
        },
    },
    "taper": {
        "goal": "Shed fatigue while keeping fitness: volume down 40-60 %, keep some intensity.",
        "benefit": "Glycogen stores refill, muscle damage repairs and Heart Rate Variability (HRV) rebounds. A good taper is worth 2-3 % "
                   "race performance without any new fitness.",
        "focus": {
            "all": ["Sleep is the main job: extra sleep 3-5 nights before the race",
                    "Carb-load 8-10 g/kg for the last 36-48 h", "No new food, shoes or gear",
                    "Logistics: travel, start number, race-morning breakfast tested"],
            "run": ["Short race-pace touches to keep the legs sharp"],
            "tri": ["Bike service and tyre check", "Pack list for three disciplines and transitions"],
        },
    },
    "race": {
        "goal": "Execute the plan.", "benefit": "All the work turns into a result.",
        "focus": {"all": ["Start conservatively and follow the pacing plan", "Fuel early and on schedule"], "run": [], "tri": []},
    },
    "post-race recovery": {
        "goal": "Recover fully before the next block.",
        "benefit": "Muscle, tendon and immune repair. Skipping it is the most common cause of illness and injury "
                   "after a race.",
        "focus": {
            "all": ["1-2 weeks easy or cross-training only", "Protein and plenty of carbs to repair tissue",
                    "Reflect: what worked, what to change for the next goal"],
            "run": ["Non-impact first (bike, swim) for the first days"], "tri": [],
        },
    },
}


def event_discipline(ev: dict) -> str:
    if ev.get("sport") in ("tri", "triathlon"):
        return "tri"
    return "tri" if str(ev.get("distance", "")).lower() in TRI_DISTANCES else ev.get("sport") or "run"


def _taper_days(sport: str) -> int:
    return 21 if sport == "run" else 14


def training_phase(days_out: int, sport: str) -> str:
    if days_out < -14:
        return "past"
    if days_out < 0:
        return "post-race recovery"
    if days_out == 0:
        return "race"
    if days_out <= _taper_days(sport):
        return "taper"
    weeks = days_out / 7
    if weeks <= 8:
        return "race-specific / peak"
    if weeks <= 16:
        return "build"
    return "base"


def phase_timeline(ev_date: date, sport: str) -> list[dict[str, str]]:
    """Calendar dates of each preparation phase, ending with 2 weeks of recovery."""
    bounds = [("base", None, ev_date - timedelta(weeks=16)),
              ("build", ev_date - timedelta(weeks=16), ev_date - timedelta(weeks=8)),
              ("race-specific / peak", ev_date - timedelta(weeks=8), ev_date - timedelta(days=_taper_days(sport))),
              ("taper", ev_date - timedelta(days=_taper_days(sport)), ev_date),
              ("race", ev_date, ev_date + timedelta(days=1)),
              ("post-race recovery", ev_date + timedelta(days=1), ev_date + timedelta(days=15))]
    return [{"phase": p, "start": s.isoformat() if s else None, "end": e.isoformat()} for p, s, e in bounds]


def phase_guide(phase: str, sport: str) -> dict[str, Any] | None:
    g = PHASE_GUIDE.get(phase)
    if not g:
        return None
    return {"goal": g["goal"], "benefit": g["benefit"], "focus": g["focus"]["all"] + g["focus"].get(sport, [])}


def event_status(events: list[dict], today: date) -> list[dict[str, Any]]:
    out = []
    for ev in sorted(events, key=lambda e: str(e["date"])):
        ev_date = ev["date"] if isinstance(ev["date"], date) else date.fromisoformat(str(ev["date"]))
        days_out = (ev_date - today).days
        goal_s = parse_hms(ev.get("goal_time"))
        sport = event_discipline(ev)
        phase = training_phase(days_out, sport)
        timeline = phase_timeline(ev_date, sport)
        nxt = next((p for p in timeline if p["start"] and p["start"] > today.isoformat()), None)
        info = {
            "name": ev["name"],
            "date": ev_date.isoformat(),
            "sport": sport,
            "distance": ev.get("distance"),
            "goal_time": ev.get("goal_time"),
            "priority": ev.get("priority", "A"),
            "days_out": days_out,
            "weeks_out": round(days_out / 7, 1),
            "phase": phase,
            "phase_timeline": timeline,
            "next_phase": {"phase": nxt["phase"], "start": nxt["start"],
                           "days": (date.fromisoformat(nxt["start"]) - today).days} if nxt else None,
            "phase_guide": phase_guide(phase, sport),
        }
        if goal_s and ev.get("distance") == "marathon":
            info["goal_pace_per_km"] = fmt_hms(goal_s / 42.195)
        out.append(info)
    return out


def focus_event(events: list[dict[str, Any]]) -> dict[str, Any] | None:
    upcoming = [e for e in events if e["days_out"] >= 0]
    return min(upcoming, key=lambda e: e["days_out"]) if upcoming else None


# ---------------------------------------------------------------- readiness


def heuristic_readiness(today_rec: dict, trends: dict, tsb: float | None) -> int:
    """0-100 readiness used as a fallback / sanity anchor for the AI."""
    if today_rec.get("readiness") is not None:
        return int(today_rec["readiness"])
    score = 70.0
    m = trends["metrics"]
    if m["hrv"]["d7"] and m["hrv"]["d28"]:
        score += 150 * (m["hrv"]["d7"] / m["hrv"]["d28"] - 1)
    if m["rhr"]["d7"] and m["rhr"]["d28"]:
        score -= 3 * (m["rhr"]["d7"] - m["rhr"]["d28"])
    if today_rec.get("sleep_score"):
        score += (today_rec["sleep_score"] - 75) * 0.4
    if tsb is not None:
        score += max(-20, min(10, tsb * 0.6))
    return int(max(0, min(100, round(score))))


# ---------------------------------------------------------------- patterns

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
# key: (label, unit, higher_is_better, threshold for a notable weekday deviation)
PATTERN_KEYS = {
    "sleep_h": ("sleep", "h", True, 0.5),
    "sleep_score": ("sleep score", "", True, 6),
    "hrv": ("Heart Rate Variability (HRV)", "ms", True, None),  # relative: 8 %
    "rhr": ("resting heart rate (RHR)", "bpm", False, 2.5),
    "stress_avg": ("stress", "", False, 6),
    "bb_high": ("body battery peak", "", True, 8),
}


def _bed_minutes(hhmm: str | None) -> int | None:
    """Bedtime as minutes after noon so 23:30 and 00:30 average sensibly."""
    if not hhmm:
        return None
    h, m = (int(x) for x in hhmm.split(":"))
    return ((h - 12) % 24) * 60 + m


def _hhmm_from_bed(minutes: float | None) -> str | None:
    if minutes is None:
        return None
    total = int(round(minutes)) + 12 * 60
    return f"{(total // 60) % 24:02d}:{total % 60:02d}"


def detect_patterns(daily: dict[str, dict], loads: dict[str, float], today: date, days: int = 56) -> dict[str, Any]:
    """Recurring patterns: weekday effects, stress by hour of day, bedtime, recovery after hard days.

    Sleep fields are stored on the date you wake up, so the 'Mon' sleep value is the night Sun -> Mon.
    """
    dates = [today - timedelta(days=i) for i in range(1, days + 1)]  # completed days only
    by_wd: dict[str, list[list[float]]] = {k: [[] for _ in range(7)] for k in (*PATTERN_KEYS, "bed")}
    hourly: list[list[float]] = [[] for _ in range(24)]
    hourly_days = 0
    for d in dates:
        rec = daily.get(d.isoformat()) or {}
        for k in PATTERN_KEYS:
            if isinstance(rec.get(k), (int, float)):
                by_wd[k][d.weekday()].append(float(rec[k]))
        bed = _bed_minutes(rec.get("sleep_start"))
        if bed is not None:
            by_wd["bed"][d.weekday()].append(bed)
        if isinstance(rec.get("stress_hourly"), list):
            hourly_days += 1
            for h, v in enumerate(rec["stress_hourly"][:24]):
                if isinstance(v, (int, float)):
                    hourly[h].append(v)

    weekday = {k: [_avg(v) for v in rows] for k, rows in by_wd.items()}
    counts = {k: [len(v) for v in rows] for k, rows in by_wd.items()}
    overall = {k: _avg(x for row in rows for x in row) for k, rows in by_wd.items()}
    stress_hour = [_avg(v) for v in hourly]

    findings: list[dict[str, str]] = []
    for k, (label, unit, higher_better, thr) in PATTERN_KEYS.items():
        base = overall[k]
        if base is None:
            continue
        limit = thr if thr is not None else 0.08 * base
        worst = None
        for wd in range(7):
            v = weekday[k][wd]
            if v is None or counts[k][wd] < 3:
                continue
            dev = (v - base) if higher_better else (base - v)  # negative = worse
            if dev <= -limit and (worst is None or dev < worst[1]):
                worst = (wd, dev, v)
        if worst:
            wd, _, v = worst
            when = f"nights before {WEEKDAYS[wd]}" if k.startswith("sleep") else f"{WEEKDAYS[wd]}s"
            findings.append({
                "area": "sleep" if k.startswith("sleep") else "stress" if k == "stress_avg" else "recovery",
                "finding": f"{label.capitalize()} is worst on {when}: {v:g}{unit} vs {base:g}{unit} average ({counts[k][wd]} samples).",
                "suggestion": "Look at what precedes this day each week (late evenings, alcohol, hard sessions, work deadlines) and protect it.",
            })

    if hourly_days >= 5:
        valid = [(h, v) for h, v in enumerate(stress_hour) if v is not None and 7 <= h <= 23]
        if valid:
            day_mean = sum(v for _, v in valid) / len(valid)
            peak = [h for h, v in valid if v >= max(40, day_mean + 8)]
            if peak:
                blocks, start = [], peak[0]
                for a, b in zip(peak, peak[1:] + [None]):
                    if b != a + 1:
                        blocks.append((start, a + 1))
                        start = b
                span = ", ".join(f"{s:02d}-{e:02d} h" for s, e in blocks)
                findings.append({
                    "area": "stress",
                    "finding": f"Stress peaks at {span} (avg {max(v for h, v in valid if h in peak):g} vs {day_mean:.0f} waking avg, {hourly_days} days).",
                    "suggestion": "Schedule a 5-10 min breathing or walking break just before these hours.",
                })
            evening = [v for h, v in valid if h >= 20]
            if evening and sum(evening) / len(evening) >= 35:
                findings.append({
                    "area": "sleep",
                    "finding": f"Evening stress stays elevated (avg {sum(evening) / len(evening):.0f} from 20 h), which delays recovery during sleep.",
                    "suggestion": "Add a wind-down hour: screens off, no hard sessions or heavy meals late.",
                })

    beds = [x for row in by_wd["bed"] for x in row]
    if len(beds) >= 10:
        mean_bed = sum(beds) / len(beds)
        sd = (sum((b - mean_bed) ** 2 for b in beds) / len(beds)) ** 0.5
        if sd >= 45:
            late = max((wd for wd in range(7) if counts["bed"][wd] >= 2), key=lambda wd: weekday["bed"][wd] or 0, default=None)
            findings.append({
                "area": "sleep",
                "finding": f"Bedtime varies by about ±{sd:.0f} min (avg {_hhmm_from_bed(mean_bed)})"
                + (f", latest before {WEEKDAYS[late]} ({_hhmm_from_bed(weekday['bed'][late])})." if late is not None else "."),
                "suggestion": "Keep bedtime within ±30 min every night, including weekends.",
            })

    hard_vals = sorted(v for v in loads.values() if v > 0)
    after_hard = None
    if len(hard_vals) >= 8:
        threshold = max(60.0, hard_vals[int(0.75 * (len(hard_vals) - 1))])
        nxt = {"hrv": [], "sleep_score": []}
        for d in dates:
            if loads.get((d - timedelta(days=1)).isoformat(), 0) >= threshold:
                rec = daily.get(d.isoformat()) or {}
                for k in nxt:
                    if isinstance(rec.get(k), (int, float)):
                        nxt[k].append(rec[k])
        after_hard = {"threshold": round(threshold), "n": len(nxt["hrv"]), "hrv": _avg(nxt["hrv"]), "sleep_score": _avg(nxt["sleep_score"])}
        if after_hard["n"] >= 3 and after_hard["hrv"] and overall["hrv"] and after_hard["hrv"] < overall["hrv"] * 0.93:
            findings.append({
                "area": "training",
                "finding": f"Heart Rate Variability (HRV) drops to {after_hard['hrv']:g} ms after days with load ≥{after_hard['threshold']} (avg {overall['hrv']:g} ms, {after_hard['n']} cases).",
                "suggestion": "Follow hard days with an easy day, extra carbs/protein after the session and an early night.",
            })

    return {
        "days": days,
        "weekdays": list(WEEKDAYS),
        "weekday": {**{k: weekday[k] for k in PATTERN_KEYS}, "bedtime": [_hhmm_from_bed(v) for v in weekday["bed"]]},
        "overall": {**{k: overall[k] for k in PATTERN_KEYS}, "bedtime": _hhmm_from_bed(overall["bed"])},
        "stress_by_hour": stress_hour,
        "stress_hour_days": hourly_days,
        "after_hard_day": after_hard,
        "findings": findings,
    }


# ---------------------------------------------------------------- form

FORM_STATES = {
    "overreaching": "Fatigue is far above fitness - absorb the load before adding more.",
    "building": "Fitness is rising with productive fatigue - keep stacking consistent sessions.",
    "detraining": "Fitness is slipping - add volume back gradually.",
    "fresh": "Well rested - a good moment for a key session or a step up in load.",
    "maintaining": "Fitness is stable - add a stimulus to make progress.",
}


# How well a day's eating / drinking supports recovery and adaptation (rough self-rating, 1 = fully).
FUEL_SCORE = {"right": 1.0, "too_much": 0.6, "unhealthy": 0.4, "too_little": 0.3, "nothing": 0.0}
FUEL_LABEL = {"right": "felt right", "too_much": "too much", "unhealthy": "nothing healthy", "too_little": "too little", "nothing": "nothing"}


def fuel_status(fuel: dict[str, dict[str, str]], today: date, days: int = 7) -> dict[str, Any] | None:
    """Eating / drinking over the last days as a factor for form: supports, neutral or limits progress."""
    rows = [(fuel or {}).get((today - timedelta(days=i)).isoformat()) or {} for i in range(days)]
    logged = [r for r in rows if any(v in FUEL_SCORE for v in r.values())]
    if len(logged) < 3:
        return None
    out: dict[str, Any] = {"days_logged": len(logged), "days": days}
    vals = []
    for k in ("food", "drink"):
        items = [r[k] for r in logged if r.get(k) in FUEL_SCORE]
        out[k] = {c: items.count(c) for c in FUEL_SCORE if items.count(c)}
        vals += [FUEL_SCORE[c] for c in items]
    pct = round(100 * sum(vals) / len(vals))
    under = sum(1 for r in logged if r.get("food") in ("too_little", "nothing") or r.get("drink") in ("too_little", "nothing"))
    junk = sum(1 for r in logged if "unhealthy" in (r.get("food"), r.get("drink")))
    effect = "supports" if pct >= 80 and under <= 1 else "limits" if pct < 60 or under >= 3 else "neutral"
    issues = []
    if under:
        issues.append(f"too little or nothing on {under} of {len(logged)} days")
    if junk:
        issues.append(f"nothing healthy on {junk} days")
    out.update({"score_pct": pct, "effect": effect, "under_fuelled_days": under, "unhealthy_days": junk,
                "note": {"supports": "Eating and drinking support recovery and adaptation.",
                         "neutral": "Eating and drinking are mostly fine" + (f" ({'; '.join(issues)})." if issues else "."),
                         "limits": "Eating / drinking likely holds back recovery and fitness gains: " + "; ".join(issues or ["often off"]) + "."}[effect]})
    return out


def form_status(series: list[dict[str, Any]], trends: dict[str, Any], fuel: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Rule-based fitness form over the last days: CTL trend, fatigue, balance and recovery signals."""
    if not series:
        return None
    cur = series[-1]

    def ago(days: int) -> dict[str, Any]:
        return series[-1 - days] if len(series) > days else series[0]

    ctl, atl, tsb = cur["ctl"], cur["atl"], cur["tsb"]
    d7, d28 = round(ctl - ago(7)["ctl"], 1), round(ctl - ago(28)["ctl"], 1)
    acwr = round(atl / ctl, 2) if ctl else None
    if tsb < -25 or (acwr and acwr > 1.5):
        state = "overreaching"
    elif d7 >= 1:
        state = "building"
    elif d7 <= -1:
        state = "detraining"
    elif tsb > 10:
        state = "fresh"
    else:
        state = "maintaining"
    m = trends.get("metrics", {})
    hrv, rhr, sleep = m.get("hrv") or {}, m.get("rhr") or {}, m.get("sleep_h") or {}
    return {
        "state": state, "meaning": FORM_STATES[state],
        "ctl": ctl, "atl": atl, "tsb": tsb, "acwr": acwr, "ctl_change_7d": d7, "ctl_change_28d": d28,
        "load_7d": round(sum(x.get("load") or 0 for x in series[-7:])),
        "load_prev_7d": round(sum(x.get("load") or 0 for x in series[-14:-7])),
        "hrv_vs_baseline_pct": round((hrv["d7"] / hrv["d28"] - 1) * 100, 1) if hrv.get("d7") and hrv.get("d28") else None,
        "rhr_vs_baseline": round(rhr["d7"] - rhr["d28"], 1) if rhr.get("d7") and rhr.get("d28") else None,
        "sleep_h_7d": sleep.get("d7"),
        "fuel_7d": fuel,
    }


# ---------------------------------------------------------------- season plan

# Share of the athlete's average weekly hours per phase (down weeks every 4th week of a block).
PHASE_LOAD = {"base": 0.9, "build": 1.05, "race-specific / peak": 1.1, "taper": 0.65, "race": 0.4, "post-race recovery": 0.45}
DOWN_WEEK = 0.75


def season_plan(events: list[dict[str, Any]], weekly_hours: float | None, volume: list[dict[str, Any]], today: date,
                past_weeks: int = 8) -> dict[str, Any] | None:
    """Week-by-week phase and target hours from now until the last event (+ recovery), with past actual hours."""
    evs = [e for e in events if e.get("days_out", -99) >= -14 and (e.get("priority") or "A") in ("A", "B")]
    if not evs:
        return None
    hours = float(weekly_hours or 6)
    actual = {w["week"]: w.get("total_hours") for w in volume}
    first = week_start(today) - timedelta(weeks=past_weeks)
    last_ev = max(date.fromisoformat(e["date"]) for e in evs)
    end = week_start(last_ev + timedelta(days=14))
    weeks: list[dict[str, Any]] = []
    wk = first
    while wk <= end:
        mid = wk + timedelta(days=3)
        done = [e for e in evs if date.fromisoformat(e["date"]) < wk and (mid - date.fromisoformat(e["date"])).days <= 14]
        nxt = [e for e in evs if date.fromisoformat(e["date"]) >= wk]
        if done:
            ev, phase = done[-1], "post-race recovery"
        elif nxt:
            ev = min(nxt, key=lambda e: e["date"])
            ev_date = date.fromisoformat(ev["date"])
            phase = "race" if wk <= ev_date <= wk + timedelta(days=6) else training_phase((ev_date - mid).days, ev["sport"])
        else:
            break
        factor = PHASE_LOAD.get(phase, 1.0)
        if phase == "taper":
            factor = 0.75 if (date.fromisoformat(ev["date"]) - mid).days > 14 else 0.6
        weeks.append({"week": wk.isoformat(), "phase": phase, "event": ev["name"], "factor": factor,
                      "actual_h": actual.get(wk.isoformat()) if wk <= today else None, "current": wk == week_start(today)})
        wk += timedelta(weeks=1)
    # Down weeks counted back from the end of each block, so they stay put as the weeks pass:
    # the last week before a new phase is always a recovery week, then every 4th week before it.
    pos = []
    for i, w in enumerate(weeks):
        cont = i and weeks[i - 1]["phase"] == w["phase"] and weeks[i - 1]["event"] == w["event"]
        pos.append(pos[-1] + 1 if cont else 0)
    remaining = 0
    for i in range(len(weeks) - 1, -1, -1):
        w = weeks[i]
        same = i + 1 < len(weeks) and weeks[i + 1]["phase"] == w["phase"] and weeks[i + 1]["event"] == w["event"]
        remaining = remaining + 1 if same else 0
        w["down_week"] = w["phase"] in ("base", "build") and remaining % 4 == 0 and pos[i] >= 2
        w["target_h"] = round(hours * w.pop("factor") * (DOWN_WEEK if w["down_week"] else 1), 1)
    return {"weekly_hours": hours, "weeks": weeks,
            "events": [{"name": e["name"], "date": e["date"], "sport": e["sport"], "priority": e.get("priority", "A")} for e in evs]}


# ---------------------------------------------------------------- planned vs done

PLAN_SPORT_MATCH = {"run": {"run"}, "bike": {"bike"}, "swim": {"swim"}, "brick": {"run", "bike"},
                    "strength": {"strength", "other"}, "mobility": {"strength", "other"}}


def _session_status(planned: dict[str, Any] | None, alt: dict[str, Any] | None, acts: list[dict[str, Any]], is_today: bool) -> tuple[str, float | None]:
    total = sum(a.get("duration_min") or 0 for a in acts)
    if not planned:
        return "none", None
    if planned.get("sport") == "rest" or planned.get("intensity") == "rest":
        return ("rest" if total < 30 else "extra"), None
    want = planned.get("duration_min") or 0
    best = 0.0
    for option in (planned, alt):
        if not option:
            continue
        parts = [option, *([option["second"]] if isinstance(option.get("second"), dict) else [])]
        done = want_all = 0.0
        for part in parts:  # each session counts up to its planned duration
            p_want = part.get("duration_min") or (want if part is option else 0) or 1
            mins = sum(a.get("duration_min") or 0 for a in acts if a.get("sport") in PLAN_SPORT_MATCH.get(part.get("sport"), set()))
            done += min(mins, p_want * 1.5)
            want_all += p_want
        best = max(best, done / max(want_all, 1))
    if best >= 0.8:
        return "hit", round(best, 2)
    if best >= 0.3 or (want and total / want >= 0.6):
        return "partial", round(max(best, total / want if want else 0), 2)
    return ("open" if is_today else "missed"), round(best, 2)


def plan_adherence(coach_history: dict[str, Any], activities: Iterable[dict], today: date, days: int = 28) -> dict[str, Any] | None:
    """Compare each day's planned session (as the coach gave it that day) with what was actually done."""
    by_day: dict[str, list[dict]] = {}
    for a in activities:
        if a.get("date"):
            by_day.setdefault(a["date"], []).append(a)
    rows = []
    for i in range(days - 1, -1, -1):
        d = today - timedelta(days=i)
        iso = d.isoformat()
        entry = coach_history.get(iso) if isinstance(coach_history.get(iso), dict) else None
        # planned_today: the session planned before today's activity (kept when the advice is regenerated afterwards)
        planned = (entry or {}).get("planned_today") or (entry or {}).get("today")
        alt = (entry or {}).get("planned_alternative") or (entry or {}).get("today_alternative")
        if not planned:  # day without an update: take the plan made the day before
            prev = coach_history.get((d - timedelta(days=1)).isoformat())
            planned = next((w for w in (prev or {}).get("plan") or [] if w.get("date") == iso), None) if isinstance(prev, dict) else None
            alt = None
        acts = by_day.get(iso, [])
        status, ratio = _session_status(planned, alt, acts, d == today)
        if status == "none" and not acts:
            continue
        rows.append({
            "date": iso, "status": status, "ratio": ratio,
            "planned": {k: planned.get(k) for k in ("sport", "title", "duration_min", "intensity", "structure", "second")
                        if planned.get(k) is not None} if planned else None,
            "done": [{"sport": a.get("sport"), "name": a.get("name"), "duration_min": a.get("duration_min")} for a in acts],
        })
    if not rows:
        return None
    score = {"hit": 1.0, "rest": 1.0, "partial": 0.5, "missed": 0.0}

    def rate(items: list[dict[str, Any]]) -> float | None:
        counted = [r for r in items if r["status"] in score]
        return round(100 * sum(score[r["status"]] for r in counted) / len(counted)) if counted else None

    weeks: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        weeks.setdefault(week_start(date.fromisoformat(r["date"])).isoformat(), []).append(r)
    counts = {s: sum(r["status"] == s for r in rows) for s in ("hit", "partial", "missed", "rest", "extra")}
    return {"days": rows, "rate": rate(rows), "counts": counts,
            "weeks": [{"week": w, "rate": rate(items), **{s: sum(r["status"] == s for r in items) for s in ("hit", "partial", "missed")}}
                      for w, items in sorted(weeks.items())]}


# ---------------------------------------------------------------- training zones

RUN_HR_ZONES = [("Z1", "Recovery", 0, 0.85), ("Z2", "Endurance", 0.85, 0.90), ("Z3", "Tempo", 0.90, 0.95),
                ("Z4", "Threshold", 0.95, 1.00), ("Z5", "VO2max", 1.00, None)]
# % of threshold pace (time per km): higher = slower
RUN_PACE_ZONES = [("Z1", "Recovery", 1.29, None), ("Z2", "Endurance", 1.14, 1.29), ("Z3", "Tempo", 1.06, 1.14),
                  ("Z4", "Threshold", 0.99, 1.06), ("Z5", "VO2max", None, 0.99)]
BIKE_POWER_ZONES = [("Z1", "Recovery", 0, 0.55), ("Z2", "Endurance", 0.56, 0.75), ("Z3", "Tempo", 0.76, 0.90),
                    ("Z4", "Threshold", 0.91, 1.05), ("Z5", "VO2max", 1.06, 1.20), ("Z6", "Anaerobic", 1.21, None)]


def _fmt_pace(sec_per_km: float | None) -> str | None:
    return fmt_hms(sec_per_km) if sec_per_km else None


def training_zones(athlete: dict[str, Any], thresholds: dict[str, Any], activities: list[dict], preds: dict[str, Any],
                   hr: dict[str, Any], today: date) -> dict[str, Any]:
    """Heart-rate, pace and power zones from settings, Garmin thresholds, race predictions or recent best efforts."""
    since = (today - timedelta(days=120)).isoformat()
    recent = [a for a in activities if (a.get("date") or "") >= since]
    max_hr = hr.get("max") or 190

    # Lactate threshold heart rate (running)
    lthr, lthr_src = athlete.get("lthr_run"), "your settings"
    if not lthr and thresholds.get("lthr_run"):
        lthr, lthr_src = thresholds["lthr_run"], "Garmin lactate threshold"
    if not lthr:
        efforts = [a["avg_hr"] for a in recent if a.get("sport") == "run" and a.get("avg_hr")
                   and 25 <= (a.get("duration_min") or 0) <= 70 and a["avg_hr"] >= 0.85 * max_hr]
        if efforts:
            lthr, lthr_src = max(efforts), "best 25-70 min run effort (last 120 days)"
        else:
            lthr, lthr_src = round(0.89 * max_hr), "estimate: 89 % of max heart rate"
    lthr = int(round(lthr))
    hr_zones = [{"zone": z, "name": n, "lo": round(lo * lthr) if lo else None, "hi": round(hi * lthr) - 1 if hi else None}
                for z, n, lo, hi in RUN_HR_ZONES]

    # Threshold pace (running), seconds per km
    tpace, tpace_src = None, None
    if thresholds.get("lt_speed_mps"):
        tpace, tpace_src = 1000 / thresholds["lt_speed_mps"], "Garmin lactate threshold"
    elif preds.get("10k_s") and preds.get("half_s"):
        tpace, tpace_src = (preds["10k_s"] / 10 + preds["half_s"] / 21.0975) / 2, "Garmin race predictions (10 km / half)"
    elif preds.get("10k_s"):
        tpace, tpace_src = preds["10k_s"] / 10 * 1.04, "Garmin 10 km prediction"
    pace_zones = [{"zone": z, "name": n, "fast": _fmt_pace(tpace * lo) if lo else None, "slow": _fmt_pace(tpace * hi) if hi else None}
                  for z, n, lo, hi in RUN_PACE_ZONES] if tpace else []

    # Functional threshold power (bike)
    ftp, ftp_src = athlete.get("ftp_bike"), "your settings"
    if not ftp and thresholds.get("ftp_bike"):
        ftp, ftp_src = thresholds["ftp_bike"], "Garmin FTP"
    if not ftp:
        rides = [a.get("norm_power") or a.get("avg_power") for a in recent if a.get("sport") == "bike"
                 and 40 <= (a.get("duration_min") or 0) <= 90 and (a.get("norm_power") or a.get("avg_power"))]
        ftp, ftp_src = (round(max(rides) * 0.95), "95 % of best 40-90 min ride power (last 120 days)") if rides else (None, None)
    power_zones = [{"zone": z, "name": n, "lo": round(lo * ftp) if lo else 0, "hi": round(hi * ftp) if hi else None}
                   for z, n, lo, hi in BIKE_POWER_ZONES] if ftp else []

    return {
        "run": {"lthr": lthr, "lthr_source": lthr_src, "hr": hr_zones,
                "threshold_pace": _fmt_pace(tpace), "pace_source": tpace_src, "pace": pace_zones},
        "bike": {"ftp": int(ftp) if ftp else None, "ftp_source": ftp_src, "power": power_zones,
                 "hr": [{"zone": z["zone"], "name": z["name"], "lo": round(z["lo"] * 0.95) if z["lo"] else None,
                         "hi": round(z["hi"] * 0.95) if z["hi"] else None} for z in hr_zones]},
        "swim": {"css": athlete.get("css_swim")},
        "max_hr": max_hr, "rest_hr": hr.get("rest"),
    }


def values_from_data(store: dict[str, Any], athlete: dict[str, Any], today: date) -> dict[str, Any]:
    """Max HR, lactate threshold HR and FTP from Garmin data only (ignoring the values typed into the settings)."""
    acts = sorted((store.get("activities") or {}).values(), key=lambda a: a.get("start", ""))
    observed = [a["max_hr"] for a in acts if a.get("max_hr")]
    max_hr = estimate_max_hr(None, acts, athlete.get("birth_year"), today)
    max_src = ("highest heart rate in your activities" if observed else
               "age formula (208 - 0.7 x age)" if athlete.get("birth_year") else "default value")
    daily = store.get("daily") or {}
    rest = estimate_resting_hr(None, daily, today)
    rest_src = "Garmin resting heart rate, 28-day average" if _window(daily, today, 0, 28, "rhr") else "default value"
    z = training_zones({**athlete, "lthr_run": None, "ftp_bike": None}, store.get("thresholds") or {}, acts,
                       store.get("race_predictions") or {}, {"max": max_hr, "rest": rest}, today)
    return {"max_hr": {"value": max_hr, "source": max_src}, "resting_hr": {"value": rest, "source": rest_src},
            "lthr_run": {"value": z["run"]["lthr"], "source": z["run"]["lthr_source"]},
            "ftp_bike": {"value": z["bike"]["ftp"], "source": z["bike"]["ftp_source"]}}


# ---------------------------------------------------------------- last session review

EASY_INTENSITIES = {"rest", "recovery", "easy", "long"}
HARD_INTENSITIES = {"tempo", "threshold", "vo2max", "race-pace"}


def _hr_zone(avg_hr: float | None, zones: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not avg_hr or not zones:
        return None
    for z in zones:
        if (z["lo"] is None or avg_hr >= z["lo"]) and (z["hi"] is None or avg_hr <= z["hi"]):
            return z
    return zones[-1] if avg_hr > (zones[-1]["lo"] or 0) else zones[0]


def _pace_zone(pace_min: float | None, tpace: str | None) -> dict[str, Any] | None:
    """Run pace zone of an average pace (decimal min/km) relative to threshold pace."""
    t = parse_hms(tpace) if tpace else None
    if not pace_min or not t:
        return None
    ratio = pace_min * 60 / t
    for z, n, lo, hi in RUN_PACE_ZONES:  # lo/hi = factors of threshold pace (higher = slower)
        if (lo is None or ratio >= lo) and (hi is None or ratio < hi):
            return {"zone": z, "name": n, "pace": _fmt_pace(pace_min * 60)}
    return None


def _power_zone(watts: float | None, zones: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not watts or not zones:
        return None
    return next((z for z in zones if watts >= (z["lo"] or 0) and (z["hi"] is None or watts <= z["hi"])), zones[-1])


def last_session(activities: list[dict[str, Any]], adherence: dict[str, Any] | None, zones: dict[str, Any],
                 today: date, days: int = 2) -> dict[str, Any] | None:
    """Execution review of the most recent session (today or the last `days` days) against the plan and the zones."""
    since = (today - timedelta(days=days)).isoformat()
    recent = [a for a in activities if since <= (a.get("date") or "") <= today.isoformat()]
    if not recent:
        return None
    act = max(recent, key=lambda a: a.get("start") or a.get("date") or "")
    row = next((r for r in (adherence or {}).get("days") or [] if r["date"] == act["date"]), None)
    planned = (row or {}).get("planned")
    status = (row or {}).get("status")
    sport = act.get("sport")
    second = (planned or {}).get("second")
    if second and status not in ("rest", "extra"):
        # two sessions planned (e.g. run + strength): judge this activity against the session of its sport
        in_second = sport in PLAN_SPORT_MATCH.get(second.get("sport"), set()) and \
            sport not in PLAN_SPORT_MATCH.get(planned.get("sport"), set())
        part = second if in_second else {k: v for k, v in planned.items() if k != "second"}
        planned = {**part, "date": act["date"]}
        match = PLAN_SPORT_MATCH.get(part.get("sport"), set())
        done_min = sum(a.get("duration_min") or 0 for a in recent if a["date"] == act["date"] and a.get("sport") in match)
        if done_min:
            status = "hit" if done_min >= 0.8 * (part.get("duration_min") or 1) else "partial"
    sz = (zones or {}).get(sport) or {}
    hr_zones = sz.get("hr") or []
    zone = _hr_zone(act.get("avg_hr"), hr_zones) if sport in ("run", "bike") else None
    z2 = next((z for z in hr_zones if z["zone"] == "Z2"), None)
    pz = _pace_zone(act.get("pace"), sz.get("threshold_pace")) if sport == "run" else None
    watts = act.get("norm_power") or act.get("avg_power")
    wz = _power_zone(watts, sz.get("power") or []) if sport == "bike" else None
    intensity = (planned or {}).get("intensity")
    easy, hard = intensity in EASY_INTENSITIES, intensity in HARD_INTENSITIES
    te = act.get("aerobic_te")
    good: list[str] = []
    improve: list[str] = []
    penalty = 0
    hr_txt = f"{round(act['avg_hr'])} bpm" if act.get("avg_hr") else ""

    if planned and planned.get("sport") == "rest":
        improve.append("A rest day was planned - this session was extra load; recovery days are part of the plan.")
        penalty += 3
    elif planned:
        want, done = planned.get("duration_min") or 0, round(act.get("duration_min") or 0)
        if status == "hit":
            good.append(f"Planned session done in full: {planned.get('title')} ({done} of {want} min).")
        elif status == "partial":
            improve.append(f"Cut short or changed: {planned.get('title')} - {done} of {want} min planned.")
            penalty += 3
    if zone and easy and z2 and z2.get("hi") and act["avg_hr"] > z2["hi"]:
        improve.append(f"Average heart rate {hr_txt} was in {zone['name'].lower()} zone ({zone['zone']}), above endurance "
                       f"zone 2 ({z2['lo']}-{z2['hi']} bpm). Easy means easy - this costs recovery and blunts the next key session.")
        penalty += 3
    elif zone and easy:
        good.append(f"Disciplined intensity: average heart rate {hr_txt} in {zone['name'].lower()} zone ({zone['zone']}).")
    if pz and easy and pz["zone"] in ("Z3", "Z4", "Z5"):
        improve.append(f"Average pace {pz['pace']}/km is {pz['name'].lower()} pace ({pz['zone']}) - too fast for an easy run.")
        penalty += 1
    if hard:
        lo4 = next((z["lo"] for z in hr_zones if z["zone"] == "Z4"), None)
        if lo4 and act.get("max_hr") and act["max_hr"] >= lo4:
            good.append(f"Reached the target intensity: max heart rate {round(act['max_hr'])} bpm (threshold zone from {lo4} bpm).")
        elif lo4 and act.get("max_hr"):
            improve.append(f"Max heart rate only {round(act['max_hr'])} bpm - the {intensity} efforts never reached threshold "
                           f"zone ({lo4}+ bpm). Commit to the hard parts.")
            penalty += 3
    if wz:
        kind = "normalized" if act.get("norm_power") else "average"
        if easy and wz["zone"] not in ("Z1", "Z2"):
            improve.append(f"Power {round(watts)} W ({kind}) was {wz['name'].lower()} zone ({wz['zone']}) - too hard for an easy ride.")
            penalty += 2
        else:
            good.append(f"Power {round(watts)} W ({kind}) in {wz['name'].lower()} zone ({wz['zone']}).")
    if sport == "bike" and act.get("norm_power") and act.get("avg_power") and (easy or intensity is None):
        vi = act["norm_power"] / act["avg_power"]
        if vi > 1.10:
            improve.append(f"Uneven pacing (variability index {vi:.2f}): surges cost energy - ride steadier.")
            penalty += 1
        elif vi <= 1.05:
            good.append(f"Very even pacing (variability index {vi:.2f}).")
    if te and te >= 4.0 and easy:
        improve.append(f"Aerobic training effect {te} is far too high for an easy session.")
        penalty += 2
    if not good and not improve:
        if zone:
            good.append(f"Average heart rate {hr_txt} in {zone['name'].lower()} zone ({zone['zone']}).")
        if te:
            good.append(f"Aerobic training effect {te}" + (f" ({str(act.get('te_label')).replace('_', ' ').lower()})." if act.get("te_label") else "."))

    score = max(1, 10 - penalty) if planned else None
    if not planned:
        rating = "unplanned"
    elif any("too hard" in t or "above endurance" in t or "far too high" in t for t in improve):
        rating = "too_hard"
    elif hard and penalty >= 3 and status == "hit":
        rating = "too_easy"
    else:
        rating = "strong" if score >= 9 else "good" if score >= 7 else "mixed"
    keep = ("date", "start", "sport", "name", "distance_km", "duration_min", "pace", "avg_hr", "max_hr", "avg_power",
            "norm_power", "cadence", "elev_gain_m", "training_load", "aerobic_te", "anaerobic_te", "te_label")
    tech = technique(act, activities)
    return {"activity": {k: act[k] for k in keep if act.get(k) is not None},
            "planned": planned, "plan_status": status,
            "hr_zone": zone["zone"] if zone else None, "pace_zone": pz["zone"] if pz else None,
            "power_zone": wz["zone"] if wz else None, "execution_score": score, "rating": rating,
            "good": good, "improve": improve, "technique": tech, "is_today": act["date"] == today.isoformat()}


# (key, label, unit, higher_is_better, relative change that counts, absolute "watch" check)
TECH_METRICS = {
    "run": [("cadence", "Cadence", "steps/min", True, 0.02, lambda v: v < 160 and "below 160 steps/min - overstriding risk; aim for quicker, shorter steps"),
            ("gct_ms", "Ground contact time", "ms", False, 0.03, lambda v: v > 300 and "above 300 ms - feet stay on the ground long; think 'hot ground'"),
            ("vert_ratio", "Vertical ratio", "%", False, 0.04, lambda v: v > 10 and "above 10 % - much energy goes up instead of forward"),
            ("vert_osc_cm", "Vertical oscillation", "cm", False, 0.05, None),
            ("stride_cm", "Stride length", "cm", True, 0.03, None),
            ("gct_balance", "Ground contact balance (left)", "%", None, 0.0, lambda v: abs(v - 50) > 1.5 and
             f"{v} % left / {round(100 - v, 1)} % right - an imbalance above 1.5 % can point to fatigue, tightness or a niggle")],
    "bike": [("cadence", "Cadence", "rpm", True, 0.04, lambda v: v < 75 and "below 75 rpm - grinding big gears tires the legs for the run")],
    "swim": [("swolf", "SWOLF (strokes + seconds per length)", "", False, 0.04, None),
             ("stroke_rate", "Stroke rate", "strokes/min", None, 0.0, None)],
}

TECH_TIPS = {
    "cadence": "often fatigue or overstriding - think shorter, quicker steps.",
    "gct_ms": "feet stay down longer, typical when legs tire - think quick, light feet.",
    "vert_ratio": "more bounce per metre - run tall and push forward, not up.",
    "vert_osc_cm": "more bounce - run tall and push forward, not up.",
    "stride_cm": "usually tired legs - don't force longer strides, keep the cadence up.",
    "swolf": "less efficient per length - focus on a long, relaxed catch.",
}


def technique(act: dict[str, Any], activities: list[dict[str, Any]], days: int = 90, limit: int = 2) -> dict[str, Any] | None:
    """Technique highlights of one session versus comparable recent sessions: only the clear positives and watch-outs."""
    sport = act.get("sport")
    spec = TECH_METRICS.get(sport)
    if not spec or not any(act.get(m[0]) for m in spec):
        return None
    since = (date.fromisoformat(act["date"]) - timedelta(days=days)).isoformat()
    hist = [a for a in activities if a.get("sport") == sport and a is not act and a.get("id") != act.get("id")
            and since <= (a.get("date") or "") <= act["date"]]
    basis = "recent sessions"
    if sport == "run" and act.get("pace"):  # cadence, contact time and stride depend on speed - compare at similar pace
        near = [a for a in hist if a.get("pace") and abs(a["pace"] - act["pace"]) <= 0.4]
        if len(near) >= 3:
            hist, basis = near, "runs at similar pace"
    good: list[tuple[float, str]] = []
    watch: list[tuple[float, str]] = []
    values = {}
    for key, label, unit, higher, rel, check in spec:
        v = act.get(key)
        if not v:
            continue
        values[key] = v
        flag = check(v) if check else None
        if flag:
            watch.append((9.0, f"{label} {flag}."))
        base = sorted(a[key] for a in hist if a.get(key))
        if higher is None or len(base) < 3:
            continue
        med = base[len(base) // 2]
        diff = (v - med) / med
        if abs(diff) < rel:
            continue
        better = (diff > 0) == higher
        u = f" {unit}" if unit else ""
        txt = f"{label} {v:g}{u} vs your usual {med:g}{u} ({'+' if diff > 0 else ''}{diff * 100:.0f} %)"
        if better and not flag:
            good.append((abs(diff) / rel, txt + "."))
        elif not better:
            watch.append((abs(diff) / rel, f"{txt} - {TECH_TIPS.get(key, 'keep an eye on it.')}"))
    if not good and not watch:
        return None if not values else {"good": [], "watch": [], "basis": basis, "compared_with": len(hist), "values": values}
    pick = lambda xs: [t for _, t in sorted(xs, key=lambda x: -x[0])[:limit]]
    return {"good": pick(good), "watch": pick(watch), "basis": basis, "compared_with": len(hist), "values": values}

# ---------------------------------------------------------------- illness check

ILLNESS_WORDS = ("sick", "illness", "feel ill", "feeling ill", "a cold", "flu", "fever", "sore throat", "cough", "covid", "krank", "erkält", "fieber",
                 "halsweh", "halsschmerz", "husten", "grippe", "schnupfen", "verkühl")


def illness_check(daily: dict[str, dict], notes: dict[str, str], today: date) -> dict[str, Any]:
    """Early warning: last 2 days vs personal 4-week baseline (resting HR up, HRV down, breathing/stress up, notes)."""
    recent = [daily.get((today - timedelta(days=i)).isoformat(), {}) for i in range(2)]

    def now(key: str) -> float | None:
        return _avg(r.get(key) for r in recent)

    def base(key: str) -> float | None:
        return _avg(daily.get((today - timedelta(days=i)).isoformat(), {}).get(key) for i in range(3, 31))

    score, signals = 0, []
    rhr, rhr_b = now("rhr"), base("rhr")
    if rhr and rhr_b and rhr - rhr_b >= 3:
        strong = rhr - rhr_b >= 5
        score += 2 if strong else 1
        signals.append(f"Resting heart rate +{rhr - rhr_b:.0f} bpm above your baseline ({rhr_b:.0f})")
    hrv, hrv_b = now("hrv"), base("hrv")
    if hrv and hrv_b and hrv < hrv_b * 0.92:
        strong = hrv < hrv_b * 0.85
        score += 2 if strong else 1
        signals.append(f"Heart Rate Variability (HRV) {100 * (hrv / hrv_b - 1):.0f} % below your baseline ({hrv_b:.0f} ms)")
    resp, resp_b = now("resp_avg"), base("resp_avg")
    if resp and resp_b and resp - resp_b >= 1:
        score += 1
        signals.append(f"Breathing rate +{resp - resp_b:.1f} breaths/min above baseline")
    stress, stress_b = now("stress_avg"), base("stress_avg")
    if stress and stress_b and stress - stress_b >= 8:
        score += 1
        signals.append(f"All-day stress +{stress - stress_b:.0f} above baseline")
    sleep_s, sleep_b = now("sleep_score"), base("sleep_score")
    if sleep_s and sleep_b and sleep_s < sleep_b - 12:
        score += 1
        signals.append(f"Sleep score {sleep_s:.0f} vs usual {sleep_b:.0f}")
    text = " ".join(str(notes.get((today - timedelta(days=i)).isoformat()) or "") for i in range(3)).lower()
    words = [w for w in ILLNESS_WORDS if (f" {w}" in f" {text}")]
    if words:
        score += 2
        signals.append(f"Your notes mention: {', '.join(words[:3])}")
    physio = any(s.startswith(("Resting", "Heart Rate Variability")) for s in signals)
    level = "high" if score >= 4 and (physio or words) else "elevated" if score >= 2 and (physio or words) else "low"
    advice = {
        "high": "Several signs your body is fighting something. Rest or only very easy movement; no intensity until the values are back to normal. Neck check: symptoms below the neck or fever mean no training; see a doctor if it gets worse.",
        "elevated": "Some early warning signs. Keep today easy and short, sleep and drink well, and check again tomorrow.",
        "low": "No signs of illness in your resting heart rate, Heart Rate Variability (HRV), breathing and stress.",
    }[level]
    return {"level": level, "score": score, "signals": signals, "advice": advice}


# ---------------------------------------------------------------- summary


def build_summary(store: dict[str, Any], config: dict[str, Any], today: date, history_days: int = 180) -> dict[str, Any]:
    athlete = config.get("athlete", {})
    daily: dict[str, dict] = store.get("daily", {})
    activities = sorted(store.get("activities", {}).values(), key=lambda a: a.get("start", ""))

    max_hr = estimate_max_hr(athlete.get("max_hr"), activities, athlete.get("birth_year"), today)
    rest_hr = estimate_resting_hr(athlete.get("resting_hr"), daily, today)
    sex = athlete.get("sex", "male")

    loads = daily_loads(activities, rest_hr, max_hr, sex)
    first_dates = [d for d in list(loads) + list(daily) if d]
    start = min((date.fromisoformat(d) for d in first_dates), default=today)
    series = fitness_series(loads, start, today)
    series_tail = series[-history_days:]
    current = series[-1] if series else {"ctl": 0, "atl": 0, "tsb": 0}

    trends = recovery_trends(daily, today)
    if current["ctl"] and current["atl"] / max(current["ctl"], 1) > 1.3:
        trends["flags"].append(
            f"Acute load ramp: fatigue (ATL) {current['atl']} vs fitness (CTL) {current['ctl']} (load ratio >1.3, elevated injury risk)"
        )
    events = event_status(config.get("events", []), today)
    today_rec = daily.get(today.isoformat(), {})
    illness = illness_check(daily, store.get("notes") or {}, today)
    if illness["level"] != "low":
        trends["flags"].append(f"Possible illness ({illness['level']}): " + "; ".join(illness["signals"]))
    volume = weekly_volume(activities, today, weeks=12)
    hr = {"max": max_hr, "rest": rest_hr}
    adherence = plan_adherence(store.get("coach_history") or {}, activities, today)
    zones = training_zones(athlete, store.get("thresholds") or {}, activities, store.get("race_predictions") or {}, hr, today)

    return {
        "today": today.isoformat(),
        "hr": hr,
        "fitness": {"current": current, "series": series_tail},
        "weekly_volume": volume,
        "season": season_plan(events, (config.get("availability") or {}).get("weekly_hours"), volume, today),
        "availability": normalize_availability(config.get("availability")),
        "adherence": adherence,
        "zones": zones,
        "targets": target_prefs(config.get("targets")),
        "last_session": last_session(activities, adherence, zones, today),
        "illness": illness,
        "recovery": trends,
        "events": events,
        "focus_event": focus_event(events),
        "readiness_heuristic": heuristic_readiness(today_rec, trends, current.get("tsb")),
        "form": form_status(series, trends, fuel_status(store.get("fuel") or {}, today)),
        "patterns": detect_patterns(daily, loads, today),
        "latest_vo2max": {
            "run": next((daily[d]["vo2max_run"] for d in sorted(daily, reverse=True) if daily[d].get("vo2max_run")), None),
            "bike": next((daily[d]["vo2max_bike"] for d in sorted(daily, reverse=True) if daily[d].get("vo2max_bike")), None),
        },
    }
