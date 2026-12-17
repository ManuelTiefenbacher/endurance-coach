"""Race predictor, race-day form projection, injury risk, swim and brick analysis. Pure functions - no I/O."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from statistics import mean, median
from typing import Any

from .metrics import ATL_DAYS, CTL_DAYS, fmt_hms, parse_hms, week_start

RIEGEL = 1.06
RUN_KM = {"5k": 5.0, "10k": 10.0, "half": 21.0975, "marathon": 42.195}
THRESHOLD_FACTOR = {"5k": 0.93, "10k": 0.97, "half": 1.03, "marathon": 1.075}  # race pace / threshold pace
TRI_703 = {"swim_km": 1.9, "bike_km": 90.0, "run": "half", "transitions_s": 300, "bike_ftp": 0.76}
RACE_TSB = (5, 25)  # race-morning form (TSB) target
TAPER_INTENSITY = 1.15  # a taper keeps the intensity: load per hour rises while the hours drop
# Typical race-time gain from consistent training: ~0.35 %/week for the first 12 weeks, then 0.15 %/week, max 7 %.
GAIN_FAST, GAIN_SLOW, GAIN_FAST_WEEKS, GAIN_MAX = 0.35, 0.15, 12, 7.0
# Perfect training (every session done as planned, sleep/fuel on point, no setbacks): upper end of what athletes gain.
PERFECT = {"fast": 0.55, "slow": 0.25, "max": 11.0}
TYPICAL = {"fast": GAIN_FAST, "slow": GAIN_SLOW, "max": GAIN_MAX}
SHOE_WARN, SHOE_LIMIT = 0.75, 800  # warn at 75 % of the shoe's life (600 of 800 km)


def _week_key(d: date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def _start(a: dict[str, Any]) -> datetime | None:
    try:
        return datetime.fromisoformat(str(a.get("start") or "").replace(" ", "T")[:19])
    except ValueError:
        return None


def _since(acts: list[dict], sport: str, since: date, until: date | None = None) -> list[dict]:
    lo, hi = since.isoformat(), (until or date.max).isoformat()
    return [a for a in acts if a.get("sport") == sport and lo <= (a.get("date") or "") < hi]


def _mmss(sec: float | None) -> str | None:
    return fmt_hms(sec) if sec else None


# ---------------------------------------------------------------- race predictor

def race_kind(ev: dict[str, Any]) -> str | None:
    dist = str(ev.get("distance") or "").lower().replace(" ", "")
    if ev.get("sport") in ("tri", "triathlon") or dist in ("70.3", "half-ironman", "halfironman"):
        return "70.3" if dist in ("70.3", "half-ironman", "halfironman", "") else None
    if ev.get("sport") not in ("run", None):
        return None
    if "half" in dist or dist.startswith("21"):
        return "half"
    if "marathon" in dist or dist.startswith("42"):
        return "marathon"
    if dist.startswith("10"):
        return "10k"
    if dist.startswith("5"):
        return "5k"
    return None


def run_estimates(acts: list[dict], zones: dict[str, Any], preds: dict[str, Any], today: date, kind: str) -> list[dict[str, Any]]:
    """Independent estimates of today's race time over a run distance (Riegel, threshold pace, Garmin)."""
    km, out = RUN_KM[kind], []
    lthr = (zones.get("run") or {}).get("lthr")
    runs = [a for a in _since(acts, "run", today - timedelta(days=90))
            if (a.get("distance_km") or 0) >= 5 and a.get("duration_min")]
    hard = [a for a in runs if lthr and (a.get("avg_hr") or 0) >= 0.88 * lthr] or runs
    if hard:
        best = min(hard, key=lambda a: a["duration_min"] * 60 * (km / a["distance_km"]) ** RIEGEL)
        out.append({"source": f"best hard run ({best['distance_km']:.1f} km on {best['date']}, Riegel formula)",
                    "s": best["duration_min"] * 60 * (km / best["distance_km"]) ** RIEGEL})
    tp = parse_hms((zones.get("run") or {}).get("threshold_pace"))
    if tp:
        out.append({"source": f"threshold pace {fmt_hms(tp)}/km", "s": tp * THRESHOLD_FACTOR[kind] * km})
    if preds.get(f"{kind}_s"):
        out.append({"source": "Garmin race prediction", "s": float(preds[f"{kind}_s"])})
    return out


def expected_gain_pct(days_out: int, rates: dict[str, float] = TYPICAL, days: int | None = None) -> float:
    """Race-time improvement from today to `days` (default: race day) if the plan is trained (taper week gains nothing)."""
    w = max(0.0, min(days if days is not None else days_out, days_out - 7) / 7)
    return round(min(rates["max"], rates["fast"] * min(w, GAIN_FAST_WEEKS) + rates["slow"] * max(0.0, w - GAIN_FAST_WEEKS)), 1)


def projected_s(pred_s: float, factor: float, days: int, days_out: int, rates: dict[str, float] = TYPICAL) -> float:
    """Finish time after `days` of training: long-run / volume penalty built away over 8 weeks, plus the fitness gain.
    Building long runs / volume is part of the gain, so the total improvement is capped at the rate's maximum."""
    def gain(d: int) -> float:  # uncapped improvement as a fraction of today's time
        return 1 - 1 / (1 + (factor - 1) * min(1.0, d / 56)) * (1 - expected_gain_pct(days_out, rates, d) / 100)
    total = gain(days_out)
    scale = min(1.0, rates["max"] / 100 / total) if total > 0 else 1.0  # cap reached on race day, not before
    return pred_s * (1 - gain(min(days, days_out)) * scale)


def projection_curve(pred_s: float, factor: float, days_out: int, today: date) -> list[dict[str, Any]]:
    """Weekly points today → race day: typical progress and perfect training."""
    pts, d = [], 0
    while True:
        pts.append({"date": (today + timedelta(days=d)).isoformat(), "typical_s": round(projected_s(pred_s, factor, d, days_out)),
                    "perfect_s": round(projected_s(pred_s, factor, d, days_out, PERFECT))})
        if d >= days_out:
            return pts
        d = min(d + 7, days_out)


def _status(diff_pct: float | None) -> str | None:
    return None if diff_pct is None else "ahead" if diff_pct <= -2 else "on_track" if diff_pct <= 2 else "behind"


def _marathon_corrections(acts: list[dict], today: date) -> tuple[float, list[str]]:
    runs = _since(acts, "run", today - timedelta(days=42))
    longest = max((a.get("distance_km") or 0 for a in runs), default=0)
    weekly = sum(a.get("distance_km") or 0 for a in _since(acts, "run", today - timedelta(days=28))) / 4
    factor, notes = 1.0, []
    if longest < 28:
        factor += 0.03
        notes.append(f"+3 %: longest run in 6 weeks is {longest:.0f} km (under 28 km)")
    elif longest < 32:
        factor += 0.015
        notes.append(f"+1.5 %: longest run in 6 weeks is {longest:.0f} km (under 32 km)")
    if weekly < 40:
        factor += 0.03
        notes.append(f"+3 %: {weekly:.0f} km running per week (under 40 km)")
    elif weekly < 55:
        factor += 0.015
        notes.append(f"+1.5 %: {weekly:.0f} km running per week (under 55 km)")
    return factor, notes


def bike_speed(power: float, mass_kg: float, cda: float = 0.30, crr: float = 0.004, rho: float = 1.2, eff: float = 0.97) -> float:
    """Steady speed in m/s on a flat road (air drag + rolling resistance), Newton's method."""
    p, v = power * eff, 10.0
    for _ in range(40):
        f = 0.5 * rho * cda * v ** 3 + crr * mass_kg * 9.81 * v - p
        v -= f / (1.5 * rho * cda * v ** 2 + crr * mass_kg * 9.81)
    return max(v, 1.0)


def _tri_prediction(acts, zones, preds, today, swim, brick, weight) -> dict[str, Any]:
    notes = []
    css = (swim or {}).get("css_s")
    if css:
        swim_s = css * 1.05 * TRI_703["swim_km"] * 10
        notes.append(f"Swim: 1.9 km at critical swim speed (CSS) + 5 % ({fmt_hms(css)}/100 m)")
    else:
        swim_s = 130 * TRI_703["swim_km"] * 10
        notes.append("Swim: no swim data - assumed 2:10/100 m (do a CSS test)")
    ftp = (zones.get("bike") or {}).get("ftp")
    rides = [a for a in _since(acts, "bike", today - timedelta(days=90)) if (a.get("duration_min") or 0) >= 60 and a.get("pace")]
    if ftp:
        power = ftp * TRI_703["bike_ftp"]
        v = bike_speed(power, (weight or 75) + 9)
        notes.append(f"Bike: {power:.0f} W (76 % of FTP {ftp} W), flat course, aero position → {v * 3.6:.1f} km/h")
    elif rides:
        v = median(a["pace"] for a in rides) * 1.03 / 3.6
        notes.append(f"Bike: your typical ride speed + 3 % → {v * 3.6:.1f} km/h (no FTP)")
    else:
        v = 30 / 3.6
        notes.append("Bike: no ride data - assumed 30 km/h")
    bike_s = TRI_703["bike_km"] * 1000 / v
    half = run_estimates(acts, zones, preds, today, "half")
    half_s = median(e["s"] for e in half) if half else 2 * 3600
    fade = (brick or {}).get("fade_pct")
    factor = 1 + min(0.15, max(0.05, ((fade or 4) + 3) / 100))
    run_s = half_s * factor
    notes.append(f"Run: half marathon {fmt_hms(half_s)} + {round((factor - 1) * 100)} % off the bike"
                 + (f" (your brick runs fade {fade:+.0f} %)" if fade is not None else ""))
    total = swim_s + bike_s + run_s + TRI_703["transitions_s"]
    return {"s": total, "notes": notes,
            "splits": [{"leg": "Swim 1.9 km", "time": fmt_hms(swim_s)}, {"leg": "Bike 90 km", "time": fmt_hms(bike_s)},
                       {"leg": "Run 21.1 km", "time": fmt_hms(run_s)}, {"leg": "Transitions", "time": fmt_hms(TRI_703["transitions_s"])}]}


def race_predictor(events: list[dict], acts: list[dict], zones: dict[str, Any], preds: dict[str, Any], today: date,
                   swim: dict | None = None, brick: dict | None = None, weight: float | None = None,
                   history: dict[str, dict] | None = None, adherence: float | None = None) -> list[dict[str, Any]]:
    """Finish time with today's fitness and on race day (after the training left) per event, vs the goal, with levers."""
    out = []
    for ev in events:
        kind = race_kind(ev)
        if ev.get("days_out", -1) < 0 or not kind:
            continue
        if kind == "70.3":
            tri = _tri_prediction(acts, zones, preds, today, swim, brick, weight)
            pred_s, notes, splits, sources = tri["s"], tri["notes"], tri["splits"], []
        else:
            sources = run_estimates(acts, zones, preds, today, kind)
            if not sources:
                continue
            pred_s, notes, splits = median(e["s"] for e in sources), [], []
        factor = 1.0
        if kind == "marathon":
            factor, more = _marathon_corrections(acts, today)
            notes = more
            pred_s *= factor
        goal_s = parse_hms(ev.get("goal_time"))
        gain = expected_gain_pct(ev["days_out"])
        race_s = projected_s(pred_s, factor, ev["days_out"], ev["days_out"])
        best_s = projected_s(pred_s, factor, ev["days_out"], ev["days_out"], PERFECT)
        notes = notes + [f"Race day: −{gain} % typical gain from {ev['days_out'] // 7} weeks of training"
                         + (" and the long-run / volume penalty built away" if factor > 1 and ev["days_out"] >= 56 else "")
                         + f" (total at most {GAIN_MAX:g} %)",
                         f"Perfect training: −{expected_gain_pct(ev['days_out'], PERFECT)} % (every session as planned, "
                         f"recovery on point, no setbacks; total at most {PERFECT['max']:g} %)"]
        diff_pct = round((pred_s / goal_s - 1) * 100, 1) if goal_s else None
        race_diff_pct = round((race_s / goal_s - 1) * 100, 1) if goal_s else None
        status = _status(race_diff_pct)
        trend = [{"date": d, "s": v[ev["name"]]} for d, v in sorted((history or {}).items()) if ev["name"] in (v or {})][-60:]
        out.append({
            "event": ev["name"], "date": ev["date"], "kind": kind, "days_out": ev["days_out"],
            "predicted_s": round(pred_s), "predicted": fmt_hms(pred_s),
            "goal": ev.get("goal_time"), "goal_s": goal_s, "diff_s": round(pred_s - goal_s) if goal_s else None,
            "diff_pct": diff_pct, "status": status, "status_today": _status(diff_pct),
            "race_day_s": round(race_s), "race_day": fmt_hms(race_s),
            "race_day_range": f"{fmt_hms(race_s * 0.985)}-{fmt_hms(race_s * 1.015)}",
            "race_diff_s": round(race_s - goal_s) if goal_s else None, "race_diff_pct": race_diff_pct,
            "best_s": round(best_s), "best": fmt_hms(best_s), "best_diff_s": round(best_s - goal_s) if goal_s else None,
            "curve": projection_curve(pred_s, factor, ev["days_out"], today),
            "gain_pct": gain, "needed_pct": round((1 - goal_s / pred_s) * 100, 1) if goal_s else None,
            "levers": levers(kind, ev, acts, zones, today, pred_s, race_s, goal_s, swim, weight, adherence, best_s),
            "pace_per_km": fmt_hms(pred_s / RUN_KM[kind]) if kind in RUN_KM else None,
            "goal_pace_per_km": fmt_hms(goal_s / RUN_KM[kind]) if goal_s and kind in RUN_KM else None,
            "sources": [{"source": e["source"], "time": fmt_hms(e["s"])} for e in sources],
            "notes": notes, "splits": splits, "trend": trend,
        })
    return out


def _when(today: date, days: int) -> str:
    return (today + timedelta(days=max(0, days))).strftime("%d %b")


def levers(kind: str, ev: dict, acts: list[dict], zones: dict[str, Any], today: date, pred_s: float, race_s: float,
           goal_s: float | None, swim: dict | None, weight: float | None, adherence: float | None,
           best_s: float | None = None) -> list[dict[str, str]]:
    """Concrete steps to reach (or keep) the goal: what has to improve, by how much and by when."""
    if not goal_s:
        return []
    out, days, weeks = [], ev["days_out"], max(1, ev["days_out"] // 7)
    behind = race_s > goal_s * 1.02
    if kind in RUN_KM:
        km, run = RUN_KM[kind], zones.get("run") or {}
        goal_pace = goal_s / km
        tp, need_tp = parse_hms(run.get("threshold_pace")), goal_pace / THRESHOLD_FACTOR[kind]
        if tp and tp > need_tp + 1:
            out.append({"area": "Threshold pace", "step": f"Today {fmt_hms(tp)}/km, the goal needs about {fmt_hms(need_tp)}/km by "
                        f"{_when(today, days - 14)} (−{tp - need_tp:.0f} s/km, {(tp - need_tp) / weeks:.1f} s per week). One threshold "
                        "session per week (e.g. 3 × 10 min → 2 × 20 min at threshold pace), make it longer every 2 weeks."})
        if kind == "marathon":
            runs6 = _since(acts, "run", today - timedelta(days=42))
            longest = max((a.get("distance_km") or 0 for a in runs6), default=0)
            weekly = sum(a.get("distance_km") or 0 for a in _since(acts, "run", today - timedelta(days=28))) / 4
            if longest < 32:
                out.append({"area": "Long run", "step": f"Longest run in 6 weeks: {longest:.0f} km. Build to 32-35 km by "
                            f"{_when(today, days - 28)}: +2 km every 1-2 weeks, every 4th week shorter."})
            if weekly < 55:
                out.append({"area": "Running volume", "step": f"{weekly:.0f} km per week now; go to 55-65 km by "
                            f"{_when(today, days - 35)}, at most +10 % per week, mostly easy (zone 2)."})
            out.append({"area": "Goal pace", "step": f"From {_when(today, days - 70)}: the last 6-12 km of the long run "
                        f"and one weekly block of 2-3 × 5 km at goal pace {fmt_hms(goal_pace)}/km, to learn the pace and fuelling."})
        elif behind:
            out.append({"area": "Goal pace", "step": f"Weekly intervals at goal pace {fmt_hms(goal_pace)}/km "
                        f"(e.g. 4-5 × {'1 km' if km <= 10 else '3 km'}), shorter recoveries every 2 weeks."})
    elif kind == "70.3":
        ftp, css = (zones.get("bike") or {}).get("ftp"), (swim or {}).get("css_s")
        mass = (weight or 75) + 9
        opts = []
        if ftp:
            t0 = TRI_703["bike_km"] * 1000 / bike_speed(ftp * TRI_703["bike_ftp"], mass)
            t1 = TRI_703["bike_km"] * 1000 / bike_speed(ftp * 1.05 * TRI_703["bike_ftp"], mass)
            opts.append((t0 - t1, {"area": "Bike (FTP)", "step": f"FTP {ftp} → {round(ftp * 1.05)} W (+5 %) saves "
                         f"~{fmt_hms(t0 - t1)} on 90 km. Two quality rides per week (sweet spot 3 × 15 min, later 2 × 20 min at threshold)."}))
        else:
            opts.append((0, {"area": "Bike (FTP)", "step": "Do an FTP test (20 min or ramp) so power targets and the bike split are precise."}))
        if css:
            saved = 3 * 1.05 * TRI_703["swim_km"] * 10
            opts.append((saved, {"area": "Swim (CSS)", "step": f"CSS {fmt_hms(css)} → {fmt_hms(css - 3)}/100 m saves ~{fmt_hms(saved)}. "
                         "Two swims per week: technique drills + 8-10 × 100 m at CSS."}))
        else:
            opts.append((0, {"area": "Swim (CSS)", "step": "Do a 400 m / 200 m CSS test (Settings → Athlete) - the swim split is a guess."}))
        saved = 10 * 21.0975 * 1.08
        opts.append((saved, {"area": "Run off the bike", "step": f"10 s/km faster saves ~{fmt_hms(saved)}. One brick per week "
                     "in build/peak (ride + 15-30 min at race pace) to cut the fade off the bike."}))
        out += [o for _, o in sorted(opts, key=lambda x: -x[0])]
    if adherence is not None and adherence < 80:
        out.insert(0, {"area": "Consistency", "step": f"Only {adherence:.0f} % of planned sessions done in the last 4 weeks. "
                       "Consistency is the biggest lever: plan sessions you can do, move rather than skip."})
    if behind and (shortfall := (1 - goal_s / race_s) * 100) > 2:
        if best_s and best_s <= goal_s * 1.02:
            step = (f"With typical progress race day lands at ~{fmt_hms(race_s)} ({shortfall:.1f} % slower than the goal); "
                    f"with near-perfect training ~{fmt_hms(best_s)} - the goal is reachable, but only if the steps above are done.")
        else:
            step = (f"Even with perfect training race day lands at ~{fmt_hms(best_s or race_s)} - the goal is out of reach this "
                    f"season. Set {fmt_hms(race_s * 0.99)}-{fmt_hms(race_s * 1.01)} as a realistic goal.")
        out.append({"area": "Goal", "step": step})
    return out[:5]


OUTLOOK_STATUS = {"ahead": "ahead", "on_track": "on track", "behind": "behind"}


def align_outlook(coach: dict[str, Any] | None, predictor: list[dict[str, Any]] | None) -> None:
    """One verdict everywhere: the race outlook takes on_track and the race-day range from the race predictor."""
    if not isinstance(coach, dict):
        return
    outlook = coach.setdefault("race_outlook", [])
    for p in predictor or []:
        if not p.get("status"):
            continue
        o = next((o for o in outlook if str(o.get("event", "")).strip().lower() == p["event"].lower()), None)
        if o is None:
            first = (p.get("levers") or [{}])[0]
            o = {"event": p["event"], "assessment": f"Today {p['predicted']}, race day ~{p['race_day']} with normal progress "
                 f"(goal {p['goal']}).", "key_focus": first.get("step", ""), "phase_focus": [], "source": "script"}
            outlook.append(o)
        o["on_track"], o["projected"] = OUTLOOK_STATUS[p["status"]], p["race_day_range"]


def record_predictions(store: dict[str, Any], predictions: list[dict[str, Any]], today: date, keep_days: int = 400) -> None:
    hist = store.setdefault("predictor_history", {})
    if predictions:
        hist[today.isoformat()] = {p["event"]: p["predicted_s"] for p in predictions}
    cutoff = (today - timedelta(days=keep_days)).isoformat()
    for d in [d for d in hist if d < cutoff]:
        del hist[d]


# ---------------------------------------------------------------- race-day form projection

def race_projection(series: list[dict], acts: list[dict], season: dict | None, focus: dict | None, today: date) -> dict | None:
    """Fitness / fatigue / form until the focus event if you train to the season plan's weekly hours (then taper)."""
    if not focus or not series or not 0 < focus.get("days_out", 0) <= 400:
        return None
    ev_date = date.fromisoformat(focus["date"])
    last28 = series[-28:]
    avg_load = mean(x["load"] for x in last28)
    hours = sum(a.get("duration_min") or 0 for a in acts if (a.get("date") or "") > (today - timedelta(days=28)).isoformat()) / 60
    per_hour = sum(x["load"] for x in last28) / hours if hours >= 2 else None
    targets = {w["week"]: w["target_h"] * (TAPER_INTENSITY if w.get("phase") in ("taper", "race") else 1)
               for w in (season or {}).get("weeks") or []}
    taper_days = 21 if focus.get("sport") == "run" else 14
    ctl, atl = series[-1]["ctl"], series[-1]["atl"]
    days, d = [], today + timedelta(days=1)
    while d <= ev_date:
        tsb = ctl - atl
        days.append({"date": d.isoformat(), "ctl": round(ctl, 1), "atl": round(atl, 1), "tsb": round(tsb, 1)})
        wk = week_start(d).isoformat()
        to_go = (ev_date - d).days
        load = targets[wk] * per_hour / 7 if per_hour and wk in targets else avg_load * (0.6 if to_go <= taper_days else 1)
        ctl += (load - ctl) / CTL_DAYS
        atl += (load - atl) / ATL_DAYS
        d += timedelta(days=1)
    race = days[-1]
    lo, hi = RACE_TSB
    state = "too_tired" if race["tsb"] < lo else "too_fresh" if race["tsb"] > hi + 5 else "on_target"
    advice = {"too_tired": "Projected race-morning form is below the target: taper longer or cut the last 2 weeks harder.",
              "too_fresh": "Projected form is very high: the taper may be too long - you would lose some fitness.",
              "on_target": "Training to the season plan lands you fresh and fit on race day."}[state]
    return {"event": focus["name"], "date": focus["date"], "basis": "season plan hours" if per_hour and targets else "current load",
            "days": days, "race_day": race, "target_tsb": list(RACE_TSB), "state": state, "advice": advice,
            "ctl_now": series[-1]["ctl"], "ctl_change": round(race["ctl"] - series[-1]["ctl"], 1)}


# ---------------------------------------------------------------- injury risk

def injury_risk(acts: list[dict], form: dict | None, gear: list[dict] | None, today: date) -> dict[str, Any]:
    """Warnings for load spikes, mileage jumps, lopsided long runs and worn shoes. Each warning has a stable key."""
    wk_key, warnings = _week_key(today), []
    week = _since(acts, "run", today - timedelta(days=6), today + timedelta(days=1))
    prior = _since(acts, "run", today - timedelta(days=34), today - timedelta(days=6))
    km7 = round(sum(a.get("distance_km") or 0 for a in week), 1)
    avg4 = round(sum(a.get("distance_km") or 0 for a in prior) / 4, 1)
    long7 = max((a.get("distance_km") or 0 for a in week), default=0)
    long_prior = max((a.get("distance_km") or 0 for a in prior), default=0)

    def add(key, level, title, detail, advice):
        warnings.append({"key": f"{key}-{level}", "level": level, "title": title, "detail": detail, "advice": advice})

    if avg4 >= 5 and km7 > avg4 * 1.3 and km7 - avg4 >= 8:
        ratio = km7 / avg4
        add(f"mileage-{wk_key}", "high" if ratio > 1.5 else "warn", "Running distance jumped",
            f"{km7:.0f} km in 7 days vs {avg4:.0f} km per week before (+{(ratio - 1) * 100:.0f} %).",
            "Keep weekly increases around 10 %: make the next runs easy and short, or swap one for a ride.")
    acwr = (form or {}).get("acwr")
    if acwr and acwr > 1.3:
        add(f"acwr-{wk_key}", "high" if acwr > 1.5 else "warn", "Training load spike",
            f"Load ratio (ATL/CTL) {acwr:.2f} - above 1.3 the injury risk rises clearly{', above 1.5 sharply' if acwr > 1.5 else ''}.",
            "Plan 2-3 easy days or a rest day before the next hard session.")
    if km7 >= 20 and long7 >= 15 and long7 / km7 > 0.4:
        add(f"longshare-{wk_key}", "warn", "Long run is a big part of the week",
            f"Longest run {long7:.0f} km = {long7 / km7 * 100:.0f} % of {km7:.0f} km this week.",
            "Spread the distance: add easy kilometres on other days instead of growing only the long run.")
    if long7 >= 14 and long_prior and long7 > long_prior * 1.2 and long7 - long_prior >= 3:
        add(f"longjump-{wk_key}", "warn", "Long run grew quickly",
            f"{long7:.0f} km vs {long_prior:.0f} km longest in the 4 weeks before.",
            "Grow the long run by about 2 km per week and keep it easy.")
    shoes = []
    for g in gear or []:
        if g.get("kind") != "shoes" or g.get("retired"):
            continue
        limit = g.get("max_km") or SHOE_LIMIT
        km = g.get("km") or 0
        pct = round(km / limit * 100)
        shoes.append({**g, "limit_km": limit, "pct": pct})
        if km >= limit:
            add(f"shoe-{g.get('id')}", "high", f"Replace your shoes: {g.get('name')}",
                f"{km:.0f} km - past the {limit:.0f} km lifetime; worn cushioning raises the strain on joints and tendons.",
                "Retire them for running (walking is fine) and break in a new pair on easy runs.")
        elif km >= limit * SHOE_WARN:
            add(f"shoe-{g.get('id')}", "warn", f"Shoes getting worn: {g.get('name')}",
                f"{km:.0f} of about {limit:.0f} km.", "Buy the next pair now and alternate them for a few weeks.")
    level = "high" if any(w["level"] == "high" for w in warnings) else "warn" if warnings else "low"
    return {"level": level, "warnings": warnings, "run_km_7d": km7, "run_km_avg_4w": avg4,
            "longest_run_7d": round(long7, 1), "shoes": shoes}


# ---------------------------------------------------------------- swim

def css_from_test(t400: str | None, t200: str | None) -> float | None:
    """Critical swim speed (CSS) in seconds per 100 m from a 400 m and a 200 m all-out time."""
    a, b = parse_hms(t400), parse_hms(t200)
    return (a - b) / 2 if a and b and a > b * 1.5 else None


def swim_analysis(acts: list[dict], athlete: dict[str, Any], today: date, has_tri: bool = False) -> dict[str, Any] | None:
    swims = [a for a in _since(acts, "swim", today - timedelta(days=120)) if a.get("pace")]
    css, src, test_date = None, None, athlete.get("css_test_date")
    if (t := css_from_test(athlete.get("css_test_400"), athlete.get("css_test_200"))):
        css, src = t, f"your CSS test{f' ({test_date})' if test_date else ''}: (400 m - 200 m time) / 2"
    elif parse_hms(athlete.get("css_swim")):
        css, src = parse_hms(athlete["css_swim"]), "your settings"
    else:
        est = css_estimate(swims)
        if est:
            css, src = est, "estimate: 97 % of your best swim pace ≥ 800 m (last 120 days)"
    if not swims and not css and not has_tri:
        return None

    def trend(key: str, lower_better: bool | None) -> dict[str, Any] | None:
        rec = [a[key] for a in _since(swims, "swim", today - timedelta(days=28)) if a.get(key)]
        old = [a[key] for a in _since(swims, "swim", today - timedelta(days=84), today - timedelta(days=28)) if a.get(key)]
        if not rec:
            return None
        r, o = mean(rec), mean(old) if old else None
        better = None if o is None or lower_better is None or abs(r - o) < 0.01 * o else (r < o) == lower_better
        return {"recent": round(r, 2), "before": round(o, 2) if o else None, "n": len(rec), "better": better}

    t = {"pace": trend("pace", True), "swolf": trend("swolf", True), "stroke_rate": trend("stroke_rate", None)}
    tips = []
    sr = (t["stroke_rate"] or {}).get("recent")
    if sr and sr < 24:
        tips.append(f"Stroke rate {sr:.0f}/min is low (long glide). Fine in the pool, but in open water and a wetsuit "
                    "a quicker turnover (about 28-32/min) holds speed better - try short sets with a tempo beeper.")
    elif sr and sr > 38:
        tips.append(f"Stroke rate {sr:.0f}/min is high with short strokes: work on the catch and a full push-back "
                    "(distance per stroke), e.g. catch-up and fist drills.")
    if (t["swolf"] or {}).get("better") is False:
        tips.append("SWOLF (time + strokes per length) got worse: technique fades - add drills and keep sets shorter but sharper.")
    elif (t["swolf"] or {}).get("better"):
        tips.append("SWOLF improved - your efficiency in the water is getting better.")
    test_due = not test_date or (today - date.fromisoformat(str(test_date))).days > 56
    if test_due and (swims or has_tri):
        tips.append("Do a CSS test: warm up, swim 400 m all out, rest 5-10 min easy, then 200 m all out; enter both "
                    "times in ⚙ Settings → Athlete. Repeat every 6-8 weeks.")
    paces = [{"name": n, "pace": f"{fmt_hms(css + lo)}–{fmt_hms(css + hi)}"} for n, lo, hi in
             (("Easy / technique", 10, 15), ("Endurance (70.3 race pace)", 4, 8), ("Threshold (CSS)", -2, 2), ("Speed", -8, -4))] if css else []
    recent = [{"date": a["date"], "km": a.get("distance_km"), "pace": _mmss((a.get("pace") or 0) * 60),
               "swolf": a.get("swolf"), "stroke_rate": a.get("stroke_rate")} for a in swims[-6:]][::-1]
    return {"css_s": round(css, 1) if css else None, "css": _mmss(css), "css_source": src, "test_date": test_date,
            "test_due": test_due, "sessions_28d": len(_since(swims, "swim", today - timedelta(days=28))),
            "trend": t, "tips": tips, "paces": paces, "recent": recent}


def css_estimate(swims: list[dict]) -> float | None:
    long = [a["pace"] for a in swims if (a.get("distance_km") or 0) >= 0.8 and a.get("pace")]
    return min(long) * 60 * 0.97 if long else None


# ---------------------------------------------------------------- bricks

def bricks(acts: list[dict], today: date, events: list[dict] | None = None) -> dict[str, Any] | None:
    """Bike sessions followed by a run within 30 min, and how much the run pace fades off the bike."""
    acts = sorted((a for a in acts if _start(a)), key=_start)
    found, used = [], set()
    for i, b in enumerate(acts):
        if b.get("sport") != "bike" or not b.get("duration_min"):
            continue
        end = _start(b) + timedelta(minutes=b["duration_min"])
        for r in acts[i + 1:i + 4]:
            gap = (_start(r) - end).total_seconds() / 60
            if gap > 30:
                break
            if r.get("sport") == "run" and gap >= -5:
                found.append((b, r, max(0, round(gap))))
                used.add(r.get("id"))
                break
    tri = [e for e in events or [] if e.get("sport") == "tri" and e.get("days_out", -1) >= 0]
    if not found and not tri:
        return None
    normal = [a for a in _since(acts, "run", today - timedelta(days=120)) if a.get("id") not in used
              and (a.get("distance_km") or 0) >= 3 and a.get("pace") and a.get("avg_hr")]
    recent = []
    for b, r, gap in found[::-1][:6]:
        ref = [a["pace"] for a in normal if r.get("avg_hr") and abs(a["avg_hr"] - r["avg_hr"]) <= 6]
        ref_pace = median(ref) if len(ref) >= 2 else None
        fade = round((r["pace"] / ref_pace - 1) * 100, 1) if ref_pace and r.get("pace") else None
        recent.append({"date": b["date"], "bike_min": b.get("duration_min"), "bike_km": b.get("distance_km"),
                       "run_min": r.get("duration_min"), "run_km": r.get("distance_km"), "gap_min": gap,
                       "run_pace": _mmss((r.get("pace") or 0) * 60), "ref_pace": _mmss(ref_pace * 60 if ref_pace else None),
                       "run_hr": r.get("avg_hr"), "fade_pct": fade})
    fades = [x["fade_pct"] for x in recent if x["fade_pct"] is not None]
    fade = round(median(fades), 1) if fades else None
    count_8w = sum(1 for b, _, _ in found if b["date"] >= (today - timedelta(days=56)).isoformat())
    tips = []
    build = [e for e in tri if e.get("phase") in ("build", "race-specific / peak")]
    if build and count_8w < 4:
        tips.append(f"{build[0]['name']} is in the {build[0]['phase']} phase: do a brick every 1-2 weeks, e.g. "
                    "60-90 min ride with the last 20 min at race power, straight into a 15-25 min run at race pace.")
    elif tri and not found:
        tips.append("No brick sessions yet. Start in the build phase with short runs (10-15 min easy) straight after a ride.")
    if fade is not None and fade > 8:
        tips.append(f"Your pace off the bike is {fade:.0f} % slower than at the same heart rate in normal runs: practise "
                    "brick runs, start with a quick cadence (short steps), ease off in the last 10 min of the ride and fuel on the bike.")
    elif fade is not None and fade <= 4:
        tips.append(f"Strong runs off the bike: only {fade:+.0f} % slower than your normal runs at the same heart rate.")
    return {"count_8w": count_8w, "count_total": len(found), "fade_pct": fade, "recent": recent, "tips": tips}


# ---------------------------------------------------------------- all together

def latest_weight(daily: dict[str, dict], athlete: dict[str, Any]) -> float | None:
    if athlete.get("weight_kg"):
        return float(athlete["weight_kg"])
    return next((daily[d]["weight_kg"] for d in sorted(daily, reverse=True) if daily[d].get("weight_kg")), None)


def analyse(store: dict[str, Any], summary: dict[str, Any], config: dict[str, Any], today: date) -> dict[str, Any]:
    """Adds `predictor`, `projection`, `injury`, `swim` and `bricks` to the summary."""
    acts = sorted((store.get("activities") or {}).values(), key=lambda a: a.get("start", ""))
    athlete = config.get("athlete") or {}
    events = summary.get("events") or []
    has_tri = any(e.get("sport") == "tri" and e.get("days_out", -1) >= 0 for e in events)
    swim = swim_analysis(acts, athlete, today, has_tri)
    brick = bricks(acts, today, events)
    out = {
        "swim": swim,
        "bricks": brick,
        "predictor": race_predictor(events, acts, summary.get("zones") or {}, store.get("race_predictions") or {}, today,
                                    swim, brick, latest_weight(store.get("daily") or {}, athlete), store.get("predictor_history"),
                                    (summary.get("adherence") or {}).get("rate")),
        "projection": race_projection(summary["fitness"]["series"], acts, summary.get("season"), summary.get("focus_event"), today),
        "injury": injury_risk(acts, summary.get("form"), store.get("gear"), today),
    }
    summary.update(out)
    return out
