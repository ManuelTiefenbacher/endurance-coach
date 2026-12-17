"""User training settings edited in the dashboard.

The YAML file in config/users/ holds the defaults; settings saved from the dashboard (stored encrypted in the
user's store) override them key by key. Everything that comes from the browser is validated here.
"""
from __future__ import annotations

import copy
import re
from datetime import date
from typing import Any

from .garmin_workout import target_prefs
from .schedule import parse_time

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
DAY_LISTS = ("rest_days", "long_run_days", "long_ride_days", "swim_days", "gym_days")
# Old single-day YAML keys -> list keys
LEGACY_DAY = {"rest_day": "rest_days", "long_run_day": "long_run_days", "long_ride_day": "long_ride_days"}
ATHLETE_NUM = {"birth_year": (1920, 2020, int), "max_hr": (120, 230, int), "resting_hr": (25, 110, int),
               "lthr_run": (100, 220, int), "ftp_bike": (50, 600, int), "weight_kg": (30, 250, float)}
CSS_TEST_TIMES = ("css_test_400", "css_test_200")  # all-out 400 m / 200 m times of the critical swim speed test
AVAIL_NUM = {"weekly_hours": (0, 40, float), "strength_sessions_per_week": (0, 7, int)}
AVAIL_BOOL = ("pool_access", "gym_access", "bike_indoor")
SPORTS = ("run", "bike", "swim", "triathlon")
_TIME = re.compile(r"^\d{1,2}(:\d{2}){1,2}$")


def weekdays(value: Any) -> list[str]:
    """Weekday names from a list or comma-separated string ("mon", "Monday", "Mo"), ordered Monday-Sunday."""
    items = value if isinstance(value, (list, tuple)) else re.split(r"[,;/ ]+", str(value or ""))
    found = {d for x in items for d in WEEKDAYS if str(x).strip() and d.lower().startswith(str(x).strip().lower()[:2])
             and len(str(x).strip()) >= 2}
    return [d for d in WEEKDAYS if d in found]


def _num(value: Any, lo: float, hi: float, kind: type) -> int | float | None:
    try:
        n = float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None
    if not lo <= n <= hi:
        return None
    return int(round(n)) if kind is int else round(n, 1)


def _text(value: Any, limit: int) -> str | None:
    s = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", str(value or "")).strip()
    return s[:limit] or None


def _time(value: Any) -> str | None:
    s = str(value or "").strip()
    return s if _TIME.match(s) else None


def _event(ev: Any) -> dict[str, Any] | None:
    if not isinstance(ev, dict) or not _text(ev.get("name"), 80):
        return None
    try:
        d = date.fromisoformat(str(ev.get("date") or ""))
    except ValueError:
        return None
    return {"name": _text(ev["name"], 80), "date": d.isoformat(),
            "sport": ev.get("sport") if ev.get("sport") in SPORTS else "run",
            "distance": _text(ev.get("distance"), 20), "goal_time": _time(ev.get("goal_time")),
            "priority": ev.get("priority") if ev.get("priority") in ("A", "B", "C") else "B"}


def sanitize(raw: Any) -> dict[str, Any]:
    """Validated settings from the dashboard; only known keys, invalid values become null (= YAML/Garmin default)."""
    raw = raw if isinstance(raw, dict) else {}
    out: dict[str, Any] = {}
    if isinstance(raw.get("athlete"), dict):
        a = raw["athlete"]
        ath: dict[str, Any] = {k: _num(a.get(k), lo, hi, t) for k, (lo, hi, t) in ATHLETE_NUM.items() if k in a}
        if "name" in a:
            ath["name"] = _text(a.get("name"), 60)
        if "sex" in a:
            ath["sex"] = a.get("sex") if a.get("sex") in ("male", "female") else None
        for k in ("css_swim", *CSS_TEST_TIMES):
            if k in a:
                ath[k] = _time(a.get(k))
        if "css_test_date" in a:
            try:
                ath["css_test_date"] = date.fromisoformat(str(a.get("css_test_date") or "")).isoformat()
            except ValueError:
                ath["css_test_date"] = None
        out["athlete"] = ath
    if isinstance(raw.get("availability"), dict):
        v = raw["availability"]
        av: dict[str, Any] = {k: _num(v.get(k), lo, hi, t) for k, (lo, hi, t) in AVAIL_NUM.items() if k in v}
        av.update({k: bool(v.get(k)) for k in AVAIL_BOOL if k in v})
        av.update({k: weekdays(v.get(k)) for k in DAY_LISTS if k in v})
        out["availability"] = av
    for key, limit in (("goals", 1000), ("notes", 1000)):
        if key in raw:
            out[key] = _text(raw.get(key), limit)
    if isinstance(raw.get("targets"), dict):  # metric per zone: run pace/hr, bike power/hr
        out["targets"] = target_prefs(raw["targets"])
    if isinstance(raw.get("events"), list):
        out["events"] = [e for e in map(_event, raw["events"][:12]) if e]
    if isinstance(raw.get("coach"), dict):
        c = raw["coach"]
        co: dict[str, Any] = {}
        if "language" in c and _text(c.get("language"), 30):
            co["language"] = _text(c.get("language"), 30)
        if "plan_days" in c and _num(c.get("plan_days"), 3, 14, int):
            co["plan_days"] = _num(c.get("plan_days"), 3, 14, int)
        if "daily_run" in c:  # "HH:MM" or None = no daily run
            co["daily_run"] = parse_time(c.get("daily_run"))
        out["coach"] = co
    return out


def normalize_availability(av: dict[str, Any] | None) -> dict[str, Any]:
    """Availability with list-valued day keys; the old single-day YAML keys are converted."""
    av = dict(av or {})
    for old, new in LEGACY_DAY.items():
        single = av.pop(old, None)
        if new not in av and single:
            av[new] = [single]
    for k in DAY_LISTS:
        av[k] = weekdays(av.get(k))
    av.pop("indoor_bike_days", None)
    av["bike_indoor"] = bool(av.get("bike_indoor"))
    av.setdefault("gym_access", (av.get("strength_sessions_per_week") or 0) > 0)
    return av


def effective_config(config: dict[str, Any], settings: dict[str, Any] | None) -> dict[str, Any]:
    """YAML config with the dashboard settings applied (settings win per key; events are replaced as a list)."""
    out = copy.deepcopy(config)
    settings = settings or {}
    for section in ("athlete", "availability", "coach"):
        base = out.get(section) or {}
        if section == "availability":
            base = normalize_availability(base)
        out[section] = {**base, **(settings.get(section) or {})}
    out["availability"] = normalize_availability(out["availability"])
    for key in ("goals", "notes", "events", "targets"):
        if key in settings:
            out[key] = settings[key]
    return out


def editable(config: dict[str, Any]) -> dict[str, Any]:
    """The effective values the dashboard settings form is pre-filled with."""
    athlete = config.get("athlete") or {}
    return {
        "athlete": {k: athlete.get(k) for k in ("name", "sex", "css_swim", *CSS_TEST_TIMES, "css_test_date", *ATHLETE_NUM)},
        "availability": normalize_availability(config.get("availability")),
        "goals": config.get("goals"),
        "notes": config.get("notes"),
        "events": [{**e, "date": str(e.get("date"))} for e in config.get("events") or []],
        "targets": target_prefs(config.get("targets")),
        "coach": {k: (config.get("coach") or {}).get(k) for k in ("language", "plan_days", "daily_run")},
    }
