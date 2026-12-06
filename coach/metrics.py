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
        flags.append(f"HRV 7-day avg {hrv['d7']} ms is >7% below 28-day baseline {hrv['d28']} ms")
    if rhr["d7"] and rhr["d28"] and rhr["d7"] > rhr["d28"] + 3:
        flags.append(f"Resting HR 7-day avg {rhr['d7']} bpm is elevated vs baseline {rhr['d28']} bpm")
    if sleep["d7"] is not None and sleep["d7"] < 7:
        flags.append(f"Average sleep only {sleep['d7']} h over the last 7 days")
    last = daily.get(today.isoformat()) or daily.get((today - timedelta(days=1)).isoformat()) or {}
    if last.get("hrv_status") in ("LOW", "UNBALANCED", "POOR"):
        flags.append(f"Garmin HRV status: {last['hrv_status']}")
    return {"metrics": trends, "flags": flags}


# ---------------------------------------------------------------- events


def training_phase(days_out: int, sport: str) -> str:
    taper_days = 21 if sport == "run" else 14
    if days_out < -14:
        return "past"
    if days_out < 0:
        return "post-race recovery"
    if days_out <= taper_days:
        return "taper"
    weeks = days_out / 7
    if weeks <= 8:
        return "race-specific / peak"
    if weeks <= 16:
        return "build"
    return "base"


def event_status(events: list[dict], today: date) -> list[dict[str, Any]]:
    out = []
    for ev in sorted(events, key=lambda e: str(e["date"])):
        ev_date = ev["date"] if isinstance(ev["date"], date) else date.fromisoformat(str(ev["date"]))
        days_out = (ev_date - today).days
        goal_s = parse_hms(ev.get("goal_time"))
        info = {
            "name": ev["name"],
            "date": ev_date.isoformat(),
            "sport": ev.get("sport"),
            "distance": ev.get("distance"),
            "goal_time": ev.get("goal_time"),
            "priority": ev.get("priority", "A"),
            "days_out": days_out,
            "weeks_out": round(days_out / 7, 1),
            "phase": training_phase(days_out, ev.get("sport", "run")),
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
            f"Acute load ramp: ATL {current['atl']} vs CTL {current['ctl']} (ratio >1.3, elevated injury risk)"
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
        "latest_vo2max": {
            "run": next((daily[d]["vo2max_run"] for d in sorted(daily, reverse=True) if daily[d].get("vo2max_run")), None),
            "bike": next((daily[d]["vo2max_bike"] for d in sorted(daily, reverse=True) if daily[d].get("vo2max_bike")), None),
        },
    }
