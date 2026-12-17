"""Turn a coach workout (sport, intensity, duration, free-text structure) into a Garmin Connect workout.

The structure text is parsed for warm-up/cool-down minutes, repeats ("5x4 min ... 2 min jog") and explicit
targets (bpm, min/km, watts). A main set of several parts ("25 min zone 2, then 15 min zone 4", "40 min easy,
then 6x20 s strides") becomes one step or repeat group per part, in order; strides are Z5 and short reps (<= 60 s)
always use pace/power because heart rate lags. Every step gets a target in the metric the athlete chose for its zone (settings; default run: pace for
Z1-Z4, heart rate for Z5; bike: power), from the text or the athlete's zones. Fallback: HR band for the intensity.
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
          description: str | None = None, secondary: dict | None = None) -> dict[str, Any]:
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
    if secondary:
        step.update(secondary)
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


_WU = r"warm[\s-]?up|\bWU\b|einlaufen|einrollen"
_CD = r"cool[\s-]?down|\bCD\b|auslaufen|ausrollen"


def _segments(text: str) -> tuple[str, str, str]:
    """(warm-up, main set, cool-down) text: clauses are split at line breaks, sentences, ';' and ', '."""
    wu, main, cd = [], [], []
    for clause in re.split(r"\n|(?<=[.;])\s+|,\s+|\s+\bthen\b\s+", text):
        (wu if re.search(_WU, clause, re.I) else cd if re.search(_CD, clause, re.I) else main).append(clause)
    return " ".join(wu), " ".join(main), " ".join(cd)


def _explicit_target(sport: str, text: str, hard: bool) -> dict[str, Any] | None:
    hrs, paces, watts = _hr_ranges(text), _paces(text), _watts(text)
    if sport == "run" and paces and hard:
        return _target("pace", *max(paces, key=lambda p: p[1]))
    if sport == "bike" and watts:
        return _target("power", *(max(watts) if hard else watts[0]))
    if hrs:
        return _target("hr", *(max(hrs, key=lambda r: r[1]) if hard else hrs[0]))
    if sport == "run" and paces:
        return _target("pace", *paces[0])
    return None


ZONES = ("Z1", "Z2", "Z3", "Z4", "Z5")
# Which metric the watch shows per zone (dashboard settings). The other one is used when a value is unknown.
TARGET_KINDS = {"run": ("pace", "hr"), "bike": ("power", "hr")}
TARGET_DEFAULTS = {"run": {"Z1": "pace", "Z2": "pace", "Z3": "pace", "Z4": "pace", "Z5": "hr"},
                   "bike": {z: "power" for z in ZONES}}


def target_prefs(raw: Any) -> dict[str, dict[str, str]]:
    """Valid per-zone target metric for run and bike; unknown values fall back to the defaults."""
    raw = raw if isinstance(raw, dict) else {}
    return {sport: {z: (v if (v := (raw.get(sport) or {}).get(z)) in TARGET_KINDS[sport] else d) for z, d in zones.items()}
            for sport, zones in TARGET_DEFAULTS.items()}


# Planned intensity -> zone, when the text names no zone
INTENSITY_ZONE = {"recovery": "Z1", "easy": "Z2", "long": "Z2", "moderate": "Z3", "tempo": "Z3", "race-pace": "Z3",
                  "threshold": "Z4", "vo2max": "Z5"}
RUN_ZONE = INTENSITY_ZONE
# Bands per zone and for the steps around the main set: fraction of FTP (bike), of lactate threshold HR (run;
# bike uses 95 % of it) and of threshold pace as time per km (run; higher = slower)
BIKE_FTP_BANDS = {"Z1": (0.45, 0.55), "Z2": (0.56, 0.75), "Z3": (0.76, 0.90), "Z4": (0.91, 1.05), "Z5": (1.06, 1.20),
                  "warmup": (0.50, 0.70), "cooldown": (0.40, 0.60), "recovery_step": (0.40, 0.55), "strides": (1.30, 1.60)}
RUN_LTHR_BANDS = {"Z1": (0.75, 0.85), "Z2": (0.85, 0.90), "Z3": (0.90, 0.95), "Z4": (0.95, 1.00), "Z5": (1.00, 1.04),
                  "warmup": (0.75, 0.90), "cooldown": (0.70, 0.85), "recovery_step": (0.70, 0.85), "strides": (1.00, 1.04)}
RUN_PACE_BANDS = {"Z1": (1.29, 1.40), "Z2": (1.14, 1.29), "Z3": (1.06, 1.14), "Z4": (0.99, 1.06), "Z5": (0.92, 0.99),
                  "warmup": (1.20, 1.40), "cooldown": (1.25, 1.45), "recovery_step": (1.25, 1.50), "strides": (0.80, 0.90)}
_ZONE_RE = re.compile(r"\b(?:zone\s*|Z)([1-5])\b", re.I)
_DURATION_RE = re.compile(r"(?<![:\d.,])(\d{1,3})\s*(?:minutes|mins|min|')(?![\w/])", re.I)


def _pace_secs(txt: Any) -> float | None:
    parts = str(txt or "").split(":")
    try:
        return sum(int(p) * 60 ** i for i, p in enumerate(reversed(parts))) or None
    except ValueError:
        return None


def _zone_of(sport: str, intensity: str, text: str, zones: dict[str, Any], hard: bool) -> str:
    """Zone named in the text ("zone 2", "Z4"), else the zone of a written run pace, else the planned intensity."""
    if m := _ZONE_RE.search(text):
        return f"Z{m.group(1)}"
    zone = INTENSITY_ZONE.get(intensity, "Z2")
    tpace = _pace_secs(((zones or {}).get("run") or {}).get("threshold_pace"))
    if sport == "run" and tpace and (paces := _paces(text)):
        slow, fast = max(paces, key=lambda p: p[1]) if hard else paces[0]
        ratio = 2000 / (slow + fast) / tpace
        zone = "Z5" if ratio < 0.99 else "Z4" if ratio < 1.06 else zone if zone in ("Z1", "Z2", "Z3") else "Z3"
    return zone


def _kind_target(kind: str, sport: str, key: str, text: str, zones: dict[str, Any], pick_max: bool) -> dict[str, Any] | None:
    """A target of one metric: the value written in this part of the text first, else the athlete's zone band."""
    found = {"pace": _paces, "hr": _hr_ranges, "power": _watts}[kind](text) if not (kind == "pace" and sport != "run") else []
    if found:
        lo, hi = max(found, key=lambda r: r[1]) if pick_max else found[0]
        return _target(kind, lo, hi)
    run = zones.get("run") or {}
    if kind == "power" and (ftp := (zones.get("bike") or {}).get("ftp")):
        return _target("power", round(BIKE_FTP_BANDS[key][0] * ftp), round(BIKE_FTP_BANDS[key][1] * ftp))
    if kind == "hr" and (lthr := run.get("lthr")):
        lthr = lthr * (0.95 if sport == "bike" else 1)
        return _target("hr", round(RUN_LTHR_BANDS[key][0] * lthr), round(RUN_LTHR_BANDS[key][1] * lthr) - 1)
    if kind == "pace" and sport == "run" and (tpace := _pace_secs(run.get("threshold_pace"))):
        lo, hi = RUN_PACE_BANDS[key]
        return _target("pace", 1000 / (tpace * hi), 1000 / (tpace * lo))
    return None


def _zone_target(sport: str, zone: str, key: str, text: str, zones: dict[str, Any] | None,
                 prefs: dict[str, dict[str, str]], pick_max: bool = False) -> dict[str, Any] | None:
    """Target for one step in the athlete's preferred metric for this zone (the other metric as fallback)."""
    if sport not in TARGET_KINDS:
        return None
    preferred = prefs[sport][zone]
    for kind in (preferred, *[k for k in TARGET_KINDS[sport] if k != preferred]):
        if t := _kind_target(kind, sport, key, text, zones or {}, pick_max):
            return t
    return None


_REPS_RE = re.compile(rf"(\d{{1,2}})\s*[x×]\s*{_N}\s*{_T}", re.I)
_REC_WORDS = r"jog|easy|recover|rest|float|spin|pause|walk|\bRI\b"
STRIDES_RE = re.compile(r"strides?|sprints?|steigerung\w*|accelerations?|pick[\s-]?ups?", re.I)


def _main_parts(main_text: str) -> list[tuple[str, Any, str]]:
    """Main set in order: ('block', secs, text) for continuous parts ('25 min in zone 2 ...') and ('reps', match, text)
    for repeats ('6 x 20 sec strides with 60 sec jog'). Paces like 4:53 min/km are not durations; a duration right
    after a repeat that reads like its recovery ('with 2 min jog') belongs to the repeat."""
    reps = list(_REPS_RE.finditer(main_text))
    tokens: list[tuple[int, str, Any]] = [(m.start(), "reps", m) for m in reps]
    for m in _DURATION_RE.finditer(main_text):
        if any(r.start() <= m.start() < r.end() for r in reps):
            continue
        prev = max((t for t in tokens if t[0] < m.start()), default=None, key=lambda t: t[0])
        before, after = main_text[max(0, m.start() - 20):m.start()], main_text[m.end():m.end() + 25]
        if prev and prev[1] == "reps" and not re.search(r"(?:then|followed by|finish\w*|after\w*)\W*$", before, re.I) and (
                re.search(rf"(?:with|{_REC_WORDS})\W*(?:\w+\W+)?$", before, re.I) or re.match(rf"[^,;\n]{{0,25}}?(?:{_REC_WORDS})", after, re.I)):
            continue
        tokens.append((m.start(), "block", int(m.group(1)) * 60))
    tokens.sort(key=lambda t: t[0])
    return [(kind, val, main_text[pos:tokens[i + 1][0] if i + 1 < len(tokens) else len(main_text)])
            for i, (pos, kind, val) in enumerate(tokens)]


def _resolve_targets(sport: str, intensity: str, text: str, hr: dict[str, Any] | None,
                     zones: dict[str, Any] | None, prefs: dict[str, dict[str, str]] | None = None) -> dict[str, dict[str, Any] | None]:
    """Targets for warm-up, main set, recovery and cool-down in the preferred metric per zone (settings), from
    each part's own text or the athlete's zones; else an HR-reserve band for the planned intensity."""
    wu_text, main_text, cd_text = _segments(text)
    hard, prefs, zones = intensity in HARD, prefs or target_prefs(None), zones or {}
    out: dict[str, dict[str, Any] | None] = {"warmup": None, "main": None, "recovery": None, "cooldown": None}
    if sport in TARGET_KINDS:
        main_zone = _zone_of(sport, intensity, main_text, zones, hard)
        out["main"] = _zone_target(sport, main_zone, main_zone, main_text, zones, prefs, hard)
        for part, seg in (("warmup", wu_text), ("cooldown", cd_text)):
            named = _ZONE_RE.search(seg)
            z = f"Z{named.group(1)}" if named else "Z1"
            out[part] = _zone_target(sport, z, z if named else part, seg, zones, prefs)
        out["recovery"] = _zone_target(sport, "Z1", "recovery_step", "", zones, prefs)
        out["main"] = out["main"] or _explicit_target(sport, main_text, hard)
        if not out["main"] and hr and hr.get("max") and hr.get("rest") and intensity in HRR_BANDS:
            lo, hi = HRR_BANDS[intensity]
            rest, mx = hr["rest"], hr["max"]
            out["main"] = _target("hr", round(rest + lo * (mx - rest)), round(rest + hi * (mx - rest)))
    return out


# Indoor bike: cadence (rpm) as a secondary target on every step
INDOOR_RE = re.compile(r"\bindoor|\btrainer|zwift|\bturbo|\brollen|\bergo\b", re.I)
LOW_CADENCE_RE = re.compile(r"low[\s-]?cadence|torque|big[\s-]?gear|strength[\s-]?endurance|kraftausdauer|\bK3\b", re.I)
CADENCE_BANDS = {"default": (85, 95), "warmup": (85, 95), "cooldown": (85, 95), "recovery_step": (85, 95),
                 "vo2max": (95, 105), "low": (60, 70)}


def _rpm(text: str) -> list[tuple[int, int]]:
    return [(int(a), int(b)) for a, b in re.findall(r"(\d{2,3})\s*[-–]\s*(\d{2,3})\s*(?:rpm|U/min)", text, re.I)
            if 40 <= int(a) < int(b) <= 140]


def _cadence(lo: int, hi: int) -> dict[str, Any]:
    return {"secondaryTargetType": {"workoutTargetTypeId": 3, "workoutTargetTypeKey": "cadence", "displayOrder": 3},
            "secondaryTargetValueOne": lo, "secondaryTargetValueTwo": hi}


def is_indoor(w: dict[str, Any]) -> bool:
    return w.get("sport") == "bike" and bool(w.get("indoor") or INDOOR_RE.search(f"{w.get('title') or ''} {w.get('structure') or ''}"))


def _cadence_targets(w: dict[str, Any], intensity: str, text: str) -> dict[str, dict[str, Any] | None]:
    """Cadence per step: rpm written in that part of the text, else (indoor rides only) a band per intensity."""
    if w.get("sport") != "bike":
        return {}
    wu_text, main_text, cd_text = _segments(text)
    indoor = is_indoor(w)
    main_key = "low" if LOW_CADENCE_RE.search(main_text) else intensity if intensity in CADENCE_BANDS else "default"

    def pick(seg: str, key: str) -> dict[str, Any] | None:
        rpm = _rpm(seg)
        return _cadence(*rpm[0]) if rpm else _cadence(*CADENCE_BANDS[key]) if indoor else None

    return {"warmup": pick(wu_text, "warmup"), "main": pick(main_text, main_key), "cooldown": pick(cd_text, "cooldown"),
            "recovery": _cadence(*CADENCE_BANDS["recovery_step"]) if indoor else None}


def build_workout(w: dict[str, Any], hr: dict[str, Any] | None = None, zones: dict[str, Any] | None = None,
                  targets: dict[str, Any] | None = None) -> dict[str, Any]:
    sport = w.get("sport")
    if sport not in SPORTS:
        raise ValueError(f"Sport '{sport}' cannot be sent to Garmin (supported: {', '.join(SPORTS)}).")
    sid, skey = SPORTS[sport]
    sport_type = {"sportTypeId": sid, "sportTypeKey": skey, "displayOrder": 1}
    intensity = w.get("intensity") or "easy"
    total = max(int(w.get("duration_min") or 30), 5) * 60
    text = str(w.get("structure") or "")

    prefs = target_prefs(targets)
    t = _resolve_targets(sport, intensity, text, hr, zones, prefs)
    main_target, wu_target, cd_target = t["main"], t["warmup"], t["cooldown"]
    rpm = _cadence_targets(w, intensity, text)

    steps: list[dict[str, Any]] = []
    if sport in ("run", "bike", "swim"):
        parts = _main_parts(_segments(text)[1]) if sport in ("run", "bike", "swim") else []
        has_reps = any(k == "reps" for k, _, _ in parts)
        has_blocks = any(k == "block" for k, _, _ in parts)
        hard = (intensity in HARD or has_reps) and not has_blocks
        wu = _minutes_near(text, _WU) or (15 * 60 if hard and total >= 40 * 60 else 0)
        cd = _minutes_near(text, _CD) or (10 * 60 if hard and total >= 40 * 60 else 0)
        if wu:
            steps.append(_step("warmup", secs=wu, target=wu_target, secondary=rpm.get("warmup")))
        used = wu + cd
        if has_reps or len(parts) >= 2:
            for kind, val, chunk in parts:
                if kind == "block":  # e.g. 25 min zone 2 progressing into 15 min zone 4: one step each
                    zone = _zone_of(sport, intensity, chunk, zones or {}, False)
                    rpm_block = _rpm(chunk)
                    steps.append(_step("interval", secs=val, description=f"{zone} {chunk.strip()}"[:100],
                                       target=_zone_target(sport, zone, zone, chunk, zones, prefs) or main_target,
                                       secondary=_cadence(*rpm_block[0]) if rpm_block else rpm.get("main")))
                    used += val
                    continue
                n, num, unit = int(val.group(1)), val.group(2), val.group(3)
                work_s, work_m = _secs(num, unit), _meters(num, unit)
                if unit.lower() == "m" and _num(num) < 100:  # "4x8m" means minutes
                    work_s, work_m = _num(num) * 60, None
                after = chunk[val.end() - val.start():]
                rec = re.search(rf"{_N}\s*(min|mins|'|sec|secs|s)\b[^,;\n]{{0,25}}?(?:{_REC_WORDS})", after, re.I) or \
                    re.search(rf"(?:{_REC_WORDS})\w*\s*[:\-–]?\s*{_N}\s*(min|mins|'|sec|secs|s)\b", after, re.I)
                rec_s = _secs(rec.group(1), rec.group(2)) if rec else min(120, max(60, (work_s or 240) / 2))
                strides = bool(STRIDES_RE.search(chunk)) and not _ZONE_RE.search(chunk)
                zone = "Z5" if strides else _zone_of(sport, intensity, chunk, zones or {}, True)
                short = (work_s or 999) <= 60 or (work_m or 999) <= 400
                step_prefs = {**prefs, sport: {**prefs[sport], zone: TARGET_KINDS[sport][0]}} if short and sport in TARGET_KINDS else prefs
                target = _zone_target(sport, zone, "strides" if strides else zone, chunk, zones, step_prefs, True) or main_target
                rpm_reps = _rpm(chunk)
                work = _step("interval", secs=work_s, meters=work_m, target=target, description=f"{zone} {chunk.strip()}"[:100],
                             secondary=_cadence(*rpm_reps[0]) if rpm_reps else rpm.get("main"))
                steps.append({
                    "type": "RepeatGroupDTO",
                    "stepType": {"stepTypeId": 6, "stepTypeKey": "repeat", "displayOrder": 6},
                    "numberOfIterations": n,
                    "endCondition": {"conditionTypeId": 7, "conditionTypeKey": "iterations", "displayOrder": 7, "displayable": False},
                    "endConditionValue": n,
                    "smartRepeat": False,
                    "workoutSteps": [work, _step("recovery", secs=rec_s, target=t["recovery"], secondary=rpm.get("recovery"))],
                })
                work_time = work_s or (work_m or 1000) / (target["targetValueTwo"] if target and target["targetType"]["workoutTargetTypeId"] == 6 else 3.3)
                used += n * (work_time + rec_s)
            if not has_blocks and total > used:  # repeats only: the rest of the planned time is easy cool-down
                cd = total - used + cd
        else:
            steps.append(_step("interval", secs=max(total - used, 300), target=main_target, description=w.get("title"),
                               secondary=rpm.get("main")))
        if cd:
            steps.append(_step("cooldown", secs=cd, target=cd_target, secondary=rpm.get("cooldown")))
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


# Second-session keywords for workouts that combine two sports in one entry ("Easy run + strength")
SPORT_WORDS = {
    "strength": r"strength|gym|core|weights|kraft|stabi|squats?|deadlifts?|lunges?|plank",
    "mobility": r"mobility|stretch\w*|yoga|foam[\s-]?roll\w*",
    "run": r"run\b|running|jog",
    "bike": r"bike|ride|cycling",
    "swim": r"swim\w*",
}
SECOND_INTENSITY = {"strength": "moderate", "mobility": "recovery"}


def split_combined(w: dict[str, Any] | None) -> dict[str, Any] | None:
    """Move a second sport packed into one workout into `second`, with its own duration and structure."""
    if not isinstance(w, dict) or w.get("second") or w.get("sport") not in SPORTS:
        return w
    title = str(w.get("title") or "")
    m = re.search(r"\s(?:\+|&|and|plus|then|und)\s", title, re.I)
    if not m:
        return w
    second_title = title[m.end():].strip()
    sport2 = next((s for s, rx in SPORT_WORDS.items() if s != w["sport"] and re.search(rf"\b(?:{rx})", second_title, re.I)), None)
    if not sport2:
        return w
    text = str(w.get("structure") or "")
    cut = re.search(rf"(?:^|\n|[.;+]\s*|\bthen\b\s*|,\s+)(?=[^.;\n,]{{0,40}}?\b(?:{SPORT_WORDS[sport2]}))", text, re.I)
    main_text, text2 = (text[:cut.start()], text[cut.end():]) if cut else (text, "")
    main_text = main_text.strip(" ,;+\n")
    text2 = re.sub(r"^(?:then|after(?:wards)?|followed by)\s*[:,]?\s*", "", text2.strip(" ,;+\n"), flags=re.I)
    total = int(w.get("duration_min") or 0)
    mins = re.search(rf"{_N}\s*(?:min|')", second_title) or re.search(rf"{_N}\s*(?:min|')", text2[:60])
    dur2 = round(_num(mins.group(1))) if mins else min(25, max(15, round(total * 0.35)))
    main_dur = total - dur2 if total - dur2 >= 15 else total
    return {**w, "title": title[:m.start()].strip(), "duration_min": main_dur, "structure": main_text or text,
            "second": {"sport": sport2, "title": second_title[:1].upper() + second_title[1:],
                       "duration_min": dur2, "intensity": SECOND_INTENSITY.get(sport2, w.get("intensity") or "easy"),
                       "structure": text2 or second_title}}


_BRICK_CUT = re.compile(r"(?:^|\n|[.;]\s*|,\s+|\bthen\b\s*|→\s*|->\s*|\bT2\b[:\s]*|followed by\s*|straight into\s*|directly into\s*)"
                        r"(?=[^.;\n,]{0,40}?\b(?:run\b|running|jog))", re.I)


def split_brick(w: dict[str, Any] | None) -> dict[str, Any] | None:
    """A brick (bike straight into a run) becomes a bike workout with the run as `second` - two Garmin workouts."""
    if not isinstance(w, dict) or w.get("sport") != "brick":
        return w
    title, text = str(w.get("title") or "Brick"), str(w.get("structure") or "")
    cut = _BRICK_CUT.search(text)
    bike_text, run_text = (text[:cut.start()], text[cut.end():]) if cut and cut.start() > 0 else (text, "")
    run_text = re.sub(r"^(?:then|after(?:wards)?|followed by|straight into|directly into|T2)\s*[:,]?\s*", "",
                      run_text.strip(" ,;\n"), flags=re.I)
    total = int(w.get("duration_min") or 0)
    m = re.search(rf"{_N}\s*(?:min|')", run_text[:80])
    run_min = round(_num(m.group(1))) if m and _num(m.group(1)) < total else min(30, max(10, round(total * 0.25)))
    return {**w, "sport": "bike", "title": f"{title} · bike", "duration_min": max(total - run_min, 10),
            "structure": bike_text.strip(" ,;\n") or text,
            "second": {"sport": "run", "title": f"{title} · run off the bike", "duration_min": run_min,
                       "intensity": w.get("intensity") or "moderate", "structure": run_text or f"{run_min} min run off the bike"}}


def split_advice(advice: dict[str, Any] | None) -> dict[str, Any] | None:
    """Apply split_combined to every workout of a coach / chat result (in place)."""
    if not isinstance(advice, dict):
        return advice
    for k in ("today", "today_alternative"):
        if advice.get(k):
            advice[k] = split_combined(advice[k])
    for k in ("plan", "sessions"):
        if isinstance(advice.get(k), list):
            advice[k] = [split_combined(w) for w in advice[k]]
    return advice


def sessions(w: dict[str, Any]) -> list[dict[str, Any]]:
    """One single-sport workout per planned session of the day."""
    w = split_combined(split_brick(w))
    main = {k: v for k, v in w.items() if k != "second"}
    second = w.get("second")
    if not second or second.get("sport") not in SPORTS:
        return [main]
    return [main, {"purpose": "", **second, "date": w.get("date")}]


def push(client: Any, w: dict[str, Any], hr: dict[str, Any] | None, today: date, previous_id: Any = None,
         zones: dict[str, Any] | None = None, indoor: bool = False, targets: dict[str, Any] | None = None) -> dict[str, Any]:
    """Create the day's workout(s) in Garmin Connect and schedule them; replaces previously sent versions.
    indoor: the athlete rides on the indoor trainer (settings) - every bike workout gets cadence targets."""
    payloads = [build_workout({**s, "indoor": s.get("indoor") or indoor}, hr, zones, targets) for s in sessions(w)]
    for old in previous_id if isinstance(previous_id, list) else [previous_id] if previous_id else []:
        try:
            client.delete_workout(old)
        except Exception:  # noqa: BLE001 - already deleted in Garmin Connect
            pass
    day = max(str(w.get("date") or today.isoformat()), today.isoformat())
    ids = []
    for payload in payloads:
        created = client.upload_workout(payload)
        workout_id = created.get("workoutId") if isinstance(created, dict) else None
        if not workout_id:
            raise RuntimeError(f"Garmin did not return a workout id: {str(created)[:200]}")
        client.schedule_workout(workout_id, day)
        ids.append(workout_id)
    return {"workout_id": ids[0], "workout_ids": ids, "date": day}
