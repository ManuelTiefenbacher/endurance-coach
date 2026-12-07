"""Training-load and recovery analytics. Pure functions - no I/O."""

from __future__ import annotations

import math
from datetime import date, timedelta
from statistics import mean
from typing import Any, Iterable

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


def form_status(series: list[dict[str, Any]], trends: dict[str, Any]) -> dict[str, Any] | None:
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
    }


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

    return {
        "today": today.isoformat(),
        "hr": {"max": max_hr, "rest": rest_hr},
        "fitness": {"current": current, "series": series_tail},
        "weekly_volume": weekly_volume(activities, today),
        "recovery": trends,
        "events": events,
        "focus_event": focus_event(events),
        "readiness_heuristic": heuristic_readiness(today_rec, trends, current.get("tsb")),
        "form": form_status(series, trends),
        "patterns": detect_patterns(daily, loads, today),
        "latest_vo2max": {
            "run": next((daily[d]["vo2max_run"] for d in sorted(daily, reverse=True) if daily[d].get("vo2max_run")), None),
            "bike": next((daily[d]["vo2max_bike"] for d in sorted(daily, reverse=True) if daily[d].get("vo2max_bike")), None),
        },
    }
