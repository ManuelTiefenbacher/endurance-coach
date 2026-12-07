"""Turn a coach workout (sport, intensity, duration, free-text structure) into a Garmin Connect workout.

The structure text is parsed for warm-up/cool-down minutes, repeats ("5x4 min ... 2 min jog") and explicit
targets (bpm, min/km, watts). Anything not found falls back to an HR band derived from the planned intensity.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

SPORTS = {
    "run": (1, "running"),
    "bike": (2, "cycling"),
    "swim": (4, "swimming"),
    "strength": (5, "strength_training"),
    "mobility": (11, "mobility"),
}
# Fraction of heart-rate reserve (Karvonen) per planned intensity.
HRR_BANDS = {
    "recovery": (0.50, 0.60), "easy": (0.60, 0.70), "long": (0.60, 0.72), "moderate": (0.70, 0.80),
    "race-pace": (0.78, 0.86), "tempo": (0.80, 0.87), "threshold": (0.87, 0.92), "vo2max": (0.92, 1.00),
}
HARD = {"tempo", "threshold", "vo2max", "race-pace"}

_NO_TARGET = {"workoutTargetTypeId": 1, "workoutTargetTypeKey": "no.target", "displayOrder": 1}
_STEP_TYPES = {"warmup": (1, 1), "cooldown": (2, 2), "interval": (3, 3), "recovery": (4, 4)}
_N = r"(\d+(?:[.,]\d+)?)"
_T = r"(min|mins|minutes|'|sec|secs|s|km|m)\b"


def _num(s: str) -> float:
    return float(s.replace(",", "."))


def _secs(value: str, unit: str) -> float | None:
    """Seconds for a time unit, None for distances."""
    unit = unit.lower()
    if unit in ("sec", "secs", "s"):
        return _num(value)
    if unit in ("min", "mins", "minutes", "'"):
        return _num(value) * 60
    return None


def _meters(value: str, unit: str) -> float | None:
    unit = unit.lower()
    if unit == "km":
        return _num(value) * 1000
    if unit == "m":
        return _num(value)
    return None


def _minutes_near(text: str, words: str) -> float | None:
    m = re.search(rf"{_N}\s*(?:min|')\w*\s*(?:easy\s+|gentle\s+|progressive\s+)?(?:{words})", text, re.I) or \
        re.search(rf"(?:{words})\w*\s*[:\-–]?\s*(?:\w+\s+){{0,2}}?{_N}\s*(?:min|')", text, re.I)
    return _num(m.group(1)) * 60 if m else None


def _hr_ranges(text: str) -> list[tuple[int, int]]:
    out = [(int(a), int(b)) for a, b in re.findall(r"(\d{2,3})\s*[-–]\s*(\d{2,3})\s*bpm", text, re.I)]
    out += [(int(a), int(b)) for a, b in re.findall(r"(?:HR\)?|heart rate)\s*(?:of\s*)?(\d{2,3})\s*[-–]\s*(\d{2,3})(?!\s*bpm)", text, re.I)]
    return [(lo, hi) for lo, hi in out if 60 <= lo < hi <= 230]


def _paces(text: str) -> list[tuple[float, float]]:
    """(slow m/s, fast m/s) for each pace or pace range per km."""
    out = []
    for m in re.finditer(r"(\d{1,2}):(\d{2})\s*(?:[-–]\s*(\d{1,2}):(\d{2}))?\s*(?:min)?\s*/\s*km", text, re.I):
        a = int(m.group(1)) * 60 + int(m.group(2))
        b = int(m.group(3)) * 60 + int(m.group(4)) if m.group(3) else None
        if b is None:
            a, b = a - 5, a + 5
        fast, slow = sorted((a, b))
        if 150 <= fast and slow <= 900:
            out.append((1000 / slow, 1000 / fast))
    return out


def _watts(text: str) -> list[tuple[int, int]]:
    return [(int(a), int(b)) for a, b in re.findall(r"(\d{2,4})\s*[-–]\s*(\d{2,4})\s*W\b", text) if int(a) < int(b)]


def _target(kind: str, lo: float, hi: float) -> dict[str, Any]:
    tid, key = {"hr": (4, "heart.rate.zone"), "pace": (6, "pace.zone"), "power": (2, "power.zone")}[kind]
    return {"targetType": {"workoutTargetTypeId": tid, "workoutTargetTypeKey": key, "displayOrder": 1},
            "targetValueOne": round(lo, 3), "targetValueTwo": round(hi, 3)}


def _step(kind: str, *, secs: float | None = None, meters: float | None = None, target: dict | None = None,
          description: str | None = None) -> dict[str, Any]:
    sid, order = _STEP_TYPES[kind]
    step: dict[str, Any] = {
        "type": "ExecutableStepDTO",
        "stepType": {"stepTypeId": sid, "stepTypeKey": kind, "displayOrder": order},
        "endCondition": ({"conditionTypeId": 3, "conditionTypeKey": "distance", "displayOrder": 3, "displayable": True}
                         if meters else {"conditionTypeId": 2, "conditionTypeKey": "time", "displayOrder": 2, "displayable": True}),
        "endConditionValue": round(meters or secs or 60),
        "targetType": _NO_TARGET,
    }
    if target:
        step.update(target)
    if description:
        step["description"] = description[:100]
    return step


def _number(steps: list[dict[str, Any]], start: int = 1) -> int:
    order = start
    for s in steps:
        s["stepOrder"] = order
        order += 1
        if s.get("type") == "RepeatGroupDTO":
            order = _number(s["workoutSteps"], order)
    return order


def build_workout(w: dict[str, Any], hr: dict[str, Any] | None = None) -> dict[str, Any]:
    sport = w.get("sport")
    if sport not in SPORTS:
        raise ValueError(f"Sport '{sport}' cannot be sent to Garmin (supported: {', '.join(SPORTS)}).")
    sid, skey = SPORTS[sport]
    sport_type = {"sportTypeId": sid, "sportTypeKey": skey, "displayOrder": 1}
    intensity = w.get("intensity") or "easy"
    total = max(int(w.get("duration_min") or 30), 5) * 60
    text = str(w.get("structure") or "")

    # Main-set target: explicit values from the text, else an HR band for the planned intensity.
    main_target = None
    if sport in ("run", "bike"):
        hrs, paces, watts = _hr_ranges(text), _paces(text), _watts(text)
        hard = intensity in HARD
        if sport == "run" and paces and hard:
            main_target = _target("pace", *max(paces, key=lambda p: p[1]))
        elif sport == "bike" and watts:
            main_target = _target("power", *(max(watts) if hard else watts[0]))
        elif hrs:
            main_target = _target("hr", *(max(hrs, key=lambda r: r[1]) if hard else hrs[0]))
        elif hr and hr.get("max") and hr.get("rest") and intensity in HRR_BANDS:
            lo, hi = HRR_BANDS[intensity]
            rest, mx = hr["rest"], hr["max"]
            main_target = _target("hr", round(rest + lo * (mx - rest)), round(rest + hi * (mx - rest)))

    steps: list[dict[str, Any]] = []
    if sport in ("run", "bike", "swim"):
        reps = re.search(rf"(\d{{1,2}})\s*[x×]\s*{_N}\s*{_T}", text, re.I)
        hard = intensity in HARD or bool(reps)
        wu = _minutes_near(text, r"warm[\s-]?up|WU|einlaufen|einrollen") or (15 * 60 if hard and total >= 40 * 60 else 0)
        cd = _minutes_near(text, r"cool[\s-]?down|CD|auslaufen|ausrollen") or (10 * 60 if hard and total >= 40 * 60 else 0)
        if wu:
            steps.append(_step("warmup", secs=wu))
        used = wu + cd
        if reps:
            n, val, unit = int(reps.group(1)), reps.group(2), reps.group(3)
            work_s, work_m = _secs(val, unit), _meters(val, unit)
            if unit.lower() == "m" and _num(val) < 100:  # "4x8m" means minutes
                work_s, work_m = _num(val) * 60, None
            after = text[reps.end():]
            rec = re.search(rf"{_N}\s*(min|mins|'|sec|secs|s)\b[^,;\n]{{0,25}}?(?:jog|easy|recover|rest|float|spin|pause|RI)", after, re.I) or \
                re.search(rf"(?:jog|easy|recovery|rest|float|spin|pause|RI)\w*\s*[:\-–]?\s*{_N}\s*(min|mins|'|sec|secs|s)\b", after, re.I)
            rec_s = _secs(rec.group(1), rec.group(2)) if rec else min(120, (work_s or 240) / 2)
            work = _step("interval", secs=work_s, meters=work_m, target=main_target)
            group = {
                "type": "RepeatGroupDTO",
                "stepType": {"stepTypeId": 6, "stepTypeKey": "repeat", "displayOrder": 6},
                "numberOfIterations": n,
                "endCondition": {"conditionTypeId": 7, "conditionTypeKey": "iterations", "displayOrder": 7, "displayable": False},
                "endConditionValue": n,
                "smartRepeat": False,
                "workoutSteps": [work, _step("recovery", secs=rec_s)],
            }
            steps.append(group)
            work_time = work_s or (work_m or 1000) / (main_target["targetValueTwo"] if main_target and main_target["targetType"]["workoutTargetTypeId"] == 6 else 3.3)
            used += n * (work_time + rec_s)
            cd = max(cd, total - used + cd) if total > used else cd
        else:
            steps.append(_step("interval", secs=max(total - used, 300), target=main_target, description=w.get("title")))
        if cd:
            steps.append(_step("cooldown", secs=cd))
    else:
        steps.append(_step("interval", secs=total, description=w.get("title")))
    _number(steps)

    description = f"{text}\n\n{w.get('purpose') or ''}".strip()
    return {
        "workoutName": str(w.get("title") or "Workout")[:60],
        "description": description[:1000],
        "sportType": sport_type,
        "estimatedDurationInSecs": total,
        "workoutSegments": [{"segmentOrder": 1, "sportType": sport_type, "workoutSteps": steps}],
    }


def push(client: Any, w: dict[str, Any], hr: dict[str, Any] | None, today: date, previous_id: Any = None) -> dict[str, Any]:
    """Create the workout in Garmin Connect and schedule it; replaces a previously sent version."""
    payload = build_workout(w, hr)
    if previous_id:
        try:
            client.delete_workout(previous_id)
        except Exception:  # noqa: BLE001 - already deleted in Garmin Connect
            pass
    created = client.upload_workout(payload)
    workout_id = created.get("workoutId") if isinstance(created, dict) else None
    if not workout_id:
        raise RuntimeError(f"Garmin did not return a workout id: {str(created)[:200]}")
    day = max(str(w.get("date") or today.isoformat()), today.isoformat())
    client.schedule_workout(workout_id, day)
    return {"workout_id": workout_id, "date": day}
