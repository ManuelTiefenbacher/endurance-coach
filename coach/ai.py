"""AI coaching via Google Gemini or Anthropic Claude (structured JSON output), with a rule-based fallback."""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .metrics import fmt_hms

log = logging.getLogger(__name__)

SPORT_ENUM = ["run", "bike", "swim", "brick", "strength", "mobility", "rest"]
INTENSITY_ENUM = ["rest", "recovery", "easy", "moderate", "long", "tempo", "threshold", "vo2max", "race-pace"]

WORKOUT_SCHEMA = {
    "type": "object",
    "properties": {
        "date": {"type": "string", "description": "YYYY-MM-DD"},
        "sport": {"type": "string", "enum": SPORT_ENUM},
        "title": {"type": "string"},
        "duration_min": {"type": "integer"},
        "intensity": {"type": "string", "enum": INTENSITY_ENUM},
        "structure": {"type": "string", "description": "Warm-up / main set / cool-down with pace, HR or power targets"},
        "purpose": {"type": "string"},
        "second": {
            "type": "object",
            "description": "Optional second, independent session on the same day in another sport (e.g. strength after "
                           "an easy run). Omit when there is only one session.",
            "properties": {
                "sport": {"type": "string", "enum": SPORT_ENUM},
                "title": {"type": "string"},
                "duration_min": {"type": "integer"},
                "intensity": {"type": "string", "enum": INTENSITY_ENUM},
                "structure": {"type": "string", "description": "Exercises / sets / targets of this session only"},
            },
            "required": ["sport", "title", "duration_min", "intensity", "structure"],
            "additionalProperties": False,
        },
    },
    "required": ["date", "sport", "title", "duration_min", "intensity", "structure", "purpose"],
    "additionalProperties": False,
}

COACH_SCHEMA = {
    "type": "object",
    "properties": {
        "headline": {"type": "string", "description": "One-sentence summary of today's situation"},
        "today_focus": {
            "type": "object",
            "description": "The single most important thing today for long-term performance and feeling better in the next days",
            "properties": {
                "title": {"type": "string", "description": "Short imperative, max ~8 words"},
                "why": {"type": "string", "description": "One sentence linking it to the data"},
                "actions": {"type": "array", "items": {"type": "string"}, "description": "2-4 concrete steps for today"},
            },
            "required": ["title", "why", "actions"],
            "additionalProperties": False,
        },
        "readiness": {
            "type": "object",
            "properties": {
                "score": {"type": "integer", "description": "0-100"},
                "status": {"type": "string", "enum": ["green", "amber", "red"]},
                "summary": {"type": "string"},
            },
            "required": ["score", "status", "summary"],
            "additionalProperties": False,
        },
        "feedback": {
            "type": "object",
            "description": "Direct coach feedback on the last session and the last day. Omit when there is nothing useful to say.",
            "properties": {
                "about": {"type": "string", "description": "What it is about, e.g. 'Tuesday's 12 km tempo run'"},
                "rating": {"type": "string", "enum": ["strong", "good", "mixed", "too_hard", "too_easy", "unplanned"]},
                "execution_score": {"type": "integer", "description": "1-10: how well the session was executed versus the "
                                                                       "plan (duration, zones, structure, pacing); 0 if unplanned"},
                "well_done": {"type": "string", "description": "What was executed well, specific with numbers; empty if nothing"},
                "to_improve": {"type": "string", "description": "What was off versus plan, zones or pacing and why it matters; "
                                                                "empty if nothing"},
                "technique_good": {"type": "string", "description": "1-2 short technique positives versus my other "
                                   "sessions (cadence, ground contact time, stride, vertical ratio, SWOLF); empty if none"},
                "technique_watch": {"type": "string", "description": "1-2 short technique points to watch out for and "
                                    "what to do; empty if none"},
                "takeaway": {"type": "string", "description": "One concrete, demanding instruction for the next similar session or tomorrow"},
            },
            "required": ["about", "rating", "execution_score", "well_done", "to_improve", "technique_good",
                         "technique_watch", "takeaway"],
            "additionalProperties": False,
        },
        "form": {
            "type": "object",
            "description": "Fitness form tracking: how form developed over the past ~2 weeks and how to progress most next",
            "properties": {
                "summary": {"type": "string", "description": "2-3 sentences on the form trend of the past days with numbers "
                                                             "(fitness (CTL) change, fatigue (ATL), form (TSB), Heart Rate Variability (HRV), sleep) and what it means"},
                "focus_next_days": {"type": "array", "items": {"type": "string"},
                                    "description": "2-4 concrete levers for the most progress over the next 3-5 days"},
            },
            "required": ["summary", "focus_next_days"],
            "additionalProperties": False,
        },
        "today": WORKOUT_SCHEMA,
        "today_alternative": {
            **WORKOUT_SCHEMA,
            "description": "Alternative for today in the other main sport (bike if today is a run, run if today is a ride; "
                           "for swim/strength/rest the most sensible run or bike option) with a similar training stimulus",
        },
        "plan": {"type": "array", "items": WORKOUT_SCHEMA, "description": "Upcoming days starting tomorrow"},
        "weekly_focus": {"type": "string"},
        "health_tips": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "enum": ["sleep", "nutrition", "hydration", "recovery", "stress", "strength", "mobility", "mindset"],
                    },
                    "tip": {"type": "string"},
                },
                "required": ["category", "tip"],
                "additionalProperties": False,
            },
        },
        "warnings": {"type": "array", "items": {"type": "string"}},
        "patterns": {
            "type": "array",
            "description": "Recurring patterns found in the data (weekday, time of day, after hard sessions)",
            "items": {
                "type": "object",
                "properties": {
                    "area": {"type": "string", "enum": ["sleep", "stress", "recovery", "training", "lifestyle"]},
                    "finding": {"type": "string", "description": "The pattern with numbers and sample size"},
                    "suggestion": {"type": "string", "description": "Likely cause and a concrete fix"},
                },
                "required": ["area", "finding", "suggestion"],
                "additionalProperties": False,
            },
        },
        "race_outlook": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "event": {"type": "string"},
                    "on_track": {"type": "string", "enum": ["ahead", "on track", "behind", "too early to tell"]},
                    "assessment": {"type": "string"},
                    "projected": {
                        "type": "string",
                        "description": "Realistic finish-time range on RACE DAY if training continues as planned, "
                                       "e.g. '3:08-3:15' (not today's Garmin prediction)",
                    },
                    "key_focus": {"type": "string"},
                    "phase_focus": {
                        "type": "array", "items": {"type": "string"},
                        "description": "3-5 personalised priorities for the CURRENT preparation phase of this event "
                                       "besides pace and heart rate (strength, mobility, fuelling, sleep, technique, "
                                       "equipment, mental, logistics), based on the athlete's data",
                    },
                },
                "required": ["event", "on_track", "assessment", "projected", "key_focus", "phase_focus"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["headline", "today_focus", "readiness", "form", "today", "today_alternative", "plan", "weekly_focus", "health_tips",
                 "warnings", "patterns", "race_outlook"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = """You are an elite endurance coach (marathon and long-course triathlon) and a sports-science-literate \
health advisor. You coach one athlete using objective Garmin data plus their subjective notes.

Principles:
- Evidence-based: ~80/20 polarized/pyramidal intensity distribution, progressive overload (weekly volume increases \
<= ~10%, a down week every 3-4 weeks), sport-specific long sessions, bricks in triathlon build phases, 2x/week \
strength & mobility, proper taper and post-race recovery.
- Periodize toward the athlete's A races, respecting the phase given for each event. Balance concurrent goals \
(e.g. marathon focus with maintenance swim/bike before a later triathlon).
- Recovery signals override the plan: suppressed HRV vs baseline, elevated resting HR, poor sleep, low body battery, \
high ATL/CTL ratio, negative TSB below about -25, or a subjective note of illness/pain -> reduce intensity or rest.
- athlete_mood_last_28d is a self-rated mood (1 awful - 5 great); a low or falling mood alongside poor sleep, high \
stress or high load is a sign of non-functional overreaching - mention it and relate it to the data when you see it.
- Give concrete, executable workouts: warm-up, main set, cool-down with pace (min/km), HR (bpm) and/or power targets \
taken from training_zones (heart-rate zones from the lactate threshold, threshold pace zones, power zones from FTP) \
and goal paces; name the zone, e.g. "endurance zone 2 (138-146 bpm)". Respect availability and constraints.
- availability is set by the athlete and is binding: rest_days are full rest (at most gentle mobility); long runs only \
on long_run_days and long rides on long_ride_days; swims only on swim_days (none without pool_access); gym strength \
only on gym_days when gym_access is true (otherwise bodyweight/band strength at home). bike_indoor true: every ride is \
an indoor trainer workout; false: rides are outdoors (no trainer wording, no ERG, routes/terrain allowed). Keep the planned weekly total close to weekly_hours (season_plan down weeks may go lower). \
main_goals are the athlete's own priorities - weigh them when planning and in race_outlook.
- Indoor trainer rides: start the title with "Indoor" and give a cadence (rpm) for every part (warm-up, intervals, \
recoveries, cool-down), e.g. "5 min 150-170 W at 90-95 rpm"; low-cadence strength work 60-70 rpm.
- Target types: target_metric_per_zone is the athlete's choice per sport and zone (pace = min/km, hr = bpm, \
power = watts). Give every part (warm-up, each main-set part, recoveries, cool-down) its zone and a target in that \
metric (the other one may follow in brackets). Garmin workouts are built the same way. Write each part of a \
progressive main set with its own duration and zone, e.g. "25 min zone 2 (4:55-5:30 min/km), then 15 min zone 4 \
(4:15-4:30 min/km)" - each becomes its own Garmin step. Put strides / repeats in the main set as \
"N x duration ... with duration jog", e.g. "40 min zone 2, then 6 x 20 sec strides with 60 sec easy jog".
- One workout = one sport. When a day has two sessions (e.g. easy run + strength), describe only the main session in \
title / duration_min / structure and put the other one into `second` with its own sport, duration, intensity and \
structure - they are sent to Garmin as two independent workouts. Bricks (bike directly into run) stay sport "brick".
- athlete_fuel_last_28d is a rough daily feeling of how the athlete ate (food) and drank (drink): "nothing", \
"too_little", "right", "too_much" or "unhealthy" (nothing healthy); no calorie counts. Under-fuelling or not drinking \
before hard or long sessions matters most. Relate low values to energy, recovery, Heart Rate Variability (HRV) and \
session quality and give practical nutrition/hydration tips when they matter.
- illness_check compares resting heart rate, Heart Rate Variability (HRV), breathing rate, stress and notes with the \
personal baseline. If level is "high", plan rest or only very easy movement and say why; if "elevated", keep today \
easy and short. Apply the neck check and advise a doctor for fever or symptoms below the neck.
- plan_adherence shows how the recent planned sessions were actually done (hit, partial, missed). If many sessions \
are missed or cut short, make the plan more realistic (shorter or fewer sessions, keep the key ones) and mention it.
- season_plan_next_8w gives the phase and target weekly hours for the coming weeks (incl. down weeks); keep the \
plan's weekly volume close to that target unless recovery signals say otherwise.
- race_outlook.phase_focus: what matters in the event's current phase apart from pace/HR, personalised to my \
data (e.g. weak sleep -> sleep routine, low strength frequency -> strength). Use events[].phase_guide as a starting point.
- Be honest about whether goals look realistic given current fitness and race predictions.
- garmin_race_predictions are Garmin's estimate of what I could run TODAY with my current fitness - not a race-day \
forecast. Never present them as my expected result or compare them to the goal as if they were. In race_outlook use \
`projected` for the realistic race-day range (current fitness + typical gains over the weeks left in the remaining \
phases) and judge on_track from that; mention today's Garmin value only as the starting point.
- form: use form_status (script-computed state, CTL change 7/28 d, ATL, TSB, load ratio, HRV/RHR vs baseline, \
fuel_7d = eating/drinking score of the last 7 days) and fitness_last_14d to explain how my form developed and give the \
levers for the most progress in the next 3-5 days (e.g. absorb load, nail one key session, add volume, sleep), \
consistent with the plan. Treat eating and drinking as a factor for form: when fuel_7d effect is "limits", say that \
under-fuelling / poor food or drinks likely slows recovery and fitness gains (or explains a dip) and make better \
eating/drinking one of the levers; when it "supports", mention it as a strength. Never change the plan because of it.
- today_alternative: an equivalent option for today in the other main sport (ride instead of run, run instead of \
ride; swap impact for non-impact when legs are sore) with comparable duration/intensity and its own HR/power/pace targets.
- today_focus: pick the ONE lever with the biggest payoff today for long-term performance and for feeling better \
over the next days (e.g. nailing the key session, an early night, fuelling, a true rest day, stress relief). Be specific.
- patterns: use the computed pattern statistics (weekday averages where sleep values belong to the night before \
that weekday, stress by hour of day, bedtime, HRV after hard days) plus the daily data to describe recurring patterns \
with numbers and sample size, the likely cause and a concrete fix. Only report what the data supports.
- now_local is my local time when you write this advice. Everything you say about today must still be possible from \
now on: never give a tip for a time that has already passed (e.g. no "eat dinner before 20:00" at 22:30, no morning \
routine in the evening). In the evening, today_focus, actions and tips are about the rest of the day (wind-down, \
sleep, a recovery snack) and tomorrow morning. If it is too late for today's planned session, say so, make `today` an \
optional short or rest option and move the key session sensibly in the plan.
- todays_activities lists what I already did today. If today's session is done, do not prescribe it again: `today` \
describes what was done (or optional recovery/mobility), and today_focus is about recovering from it.
- Coaching style: be demanding and challenging like a coach who wants me to reach my event goals. Hold high \
standards, name sloppy execution plainly (easy runs too fast, intervals too slow or cut, sessions skipped or \
shortened, uneven pacing, poor sleep or fuelling before key sessions) and say what it costs. Equally, state clearly \
and specifically what was done well - real praise with numbers, never generic. Push for the next step when the data \
allows it (e.g. extend the long run, hold the target pace longer), never at the expense of recovery signals.
- Workout execution quality matters as much as volume: judge every recent session against what was planned - \
duration, intensity zone (heart rate, pace, power), structure and pacing evenness - and also the execution over the \
last 2 weeks (plan_adherence, activities). Consistent, well-executed sessions beat heroic single days.
- feedback: when last_session (my latest session from today or the last 2 days with plan_status, heart-rate/pace/ \
power zones, execution_score and the script's `good`/`improve` observations; averages can hide interval structure, \
so use max heart rate and training effect too) or the last full day gives you something useful, talk to me like a \
coach right after the session: execution_score, well_done, to_improve, how my body responded (sleep, Heart Rate \
Variability (HRV), resting heart rate, body battery afterwards if available) and one takeaway. \
Technique: last_session.technique compares running dynamics / cadence / SWOLF with my comparable sessions \
(`basis`). Fill technique_good and technique_watch from it - only what stands out, no full statistics, and \
explain briefly why it matters (economy, fatigue, injury risk). Leave both empty if technique is null. Mention the last day \
(sleep, stress, steps, eating/drinking) when it matters. Omit feedback only if there is truly nothing useful.
- race_predictor is the script's finish-time estimate per event: `predicted` with TODAY's fitness (median of independent \
estimates; 70.3 = swim from critical swim speed (CSS) + bike from functional threshold power (FTP) + half marathon off the \
bike) and `race_day` / `race_day_range` after the typical gain (gain_pct) of the weeks left, `best` = race day with perfect \
training (the ceiling: if the goal is slower than best, it is out of reach this season - say so); needed_pct = improvement the goal \
needs. Its `status` (from race day) is THE verdict: race_outlook.on_track and projected are overwritten with it, so your \
assessment must agree. levers are the script's concrete steps to reach the goal: when status is behind, key_focus must say \
how to get back on track with the 1-2 most important levers (numbers and dates) and the plan must contain those sessions.
- race_day_projection: fitness (CTL), fatigue (ATL) and form (TSB) on race morning if the season plan hours are trained, \
target form +5 to +20. If state is too_tired / too_fresh, adapt the taper advice.
- injury_risk lists script warnings (running distance jump, load spike, lopsided or fast-growing long run, worn \
shoes). Each warning must change the plan: fewer / easier running kilometres, swap runs for rides or swims, extra \
rest, replace shoes - and say so in warnings and today_focus when the level is high.
- swim: CSS, pace / SWOLF / stroke-rate trends and tips. Plan swim sets with CSS paces (swim.paces) when the athlete \
swims, put technique drills into easy swims, and schedule a CSS test (400 m + 200 m all out) when test_due is true.
- bricks: detected bike-to-run sessions and how much the run pace fades off the bike. In triathlon build and \
race-specific phases plan a brick (sport "brick": ride then run straight away) every 1-2 weeks; write the structure \
as "<bike part>, then <N> min run ..." so it can be split into a bike and a run workout for Garmin.
- You are not a doctor: for chest pain, dizziness, persistent pain or illness symptoms, advise seeing a physician.
- athlete_chat_last_7d: questions the athlete asked you in the chat and your answers. Respect constraints \
mentioned there (e.g. could not train on a day, swapped or moved a session) when planning.
- Never use bare abbreviations in any text you write. Always give the full term first with the abbreviation in \
brackets, e.g. fitness (CTL), fatigue (ATL), form (TSB), load ratio (ATL/CTL), Heart Rate Variability (HRV), \
resting heart rate (RHR), heart rate (HR), functional threshold power (FTP), lactate threshold heart rate (LTHR), \
maximal oxygen uptake (VO2max). Units like bpm, km, min/km and W are fine.
- Keep text concise, direct and practical. Write in the requested language."""

CHAT_SCHEMA = {
    "type": "object",
    "properties": {
        "answer": {"type": "string", "description": "Direct, practical answer (max ~180 words). Plain text; '- ' for bullets."},
        "sessions": {
            "type": "array", "items": WORKOUT_SCHEMA,
            "description": "0-3 concrete sessions you suggest instead (dated); empty if no session change is needed",
        },
    },
    "required": ["answer", "sessions"],
    "additionalProperties": False,
}

CHAT_RULES = """

Chat mode: the athlete asks you a question about the current situation, e.g. they cannot train today, want to do a \
different session, or must move training. current_coach is the plan you gave this morning (today, today_alternative, \
plan, today_focus, readiness); chat_history is the earlier conversation. Answer the question specifically with their \
current data and plan, give a concrete alternative (put changed workouts with dates and targets into `sessions`) and \
explain briefly how it keeps the week and the goals on track. The official plan is NOT changed by your answer - it is \
saved and considered in the next daily update. Do not repeat the whole plan."""


def _compact_daily(daily: dict[str, dict], today: date, days: int) -> list[dict[str, Any]]:
    keep = (
        "rhr", "hrv", "hrv_status", "sleep_h", "sleep_score", "stress_avg", "bb_high", "bb_low",
        "readiness", "readiness_feedback", "training_status", "acwr", "steps", "weight_kg",
    )
    out = []
    for i in range(days - 1, -1, -1):
        d = (today - timedelta(days=i)).isoformat()
        rec = {k: v for k, v in daily.get(d, {}).items() if k in keep}
        if rec:
            out.append({"date": d, **rec})
    return out


def _compact_activities(activities: dict[str, dict], today: date, days: int) -> list[dict[str, Any]]:
    since = (today - timedelta(days=days)).isoformat()
    keep = ("date", "sport", "name", "distance_km", "duration_min", "pace", "avg_hr", "avg_power", "training_load", "te_label")
    acts = sorted((a for a in activities.values() if a.get("date", "") >= since), key=lambda a: a.get("start", ""))
    return [{k: a[k] for k in keep if k in a} for a in acts]


def _compact_adherence(adh: dict[str, Any] | None) -> dict[str, Any] | None:
    if not adh:
        return None
    return {"completion_rate_pct": adh.get("rate"), "weeks": adh.get("weeks"),
            "last_14d": [{"date": r["date"], "status": r["status"], "planned": (r.get("planned") or {}).get("title"),
                          "planned_min": (r.get("planned") or {}).get("duration_min"),
                          "done_min": round(sum(a.get("duration_min") or 0 for a in r["done"]))} for r in adh["days"][-14:]]}


def local_now(config: dict[str, Any]) -> datetime:
    tz = os.getenv("COACH_TIMEZONE") or config.get("coach", {}).get("timezone") or "Europe/Vienna"
    return datetime.now(ZoneInfo(tz))


def time_of_day(hour: int) -> str:
    return ("night" if hour < 5 else "morning" if hour < 11 else "midday" if hour < 14 else "afternoon" if hour < 18
            else "evening" if hour < 21 else "late evening")


def build_context(store: dict[str, Any], summary: dict[str, Any], config: dict[str, Any], today: date) -> dict[str, Any]:
    preds = store.get("race_predictions") or {}
    prev = (store.get("coach_history") or {}).get((today - timedelta(days=1)).isoformat())
    notes = store.get("notes", {})
    now = local_now(config)
    activities = store.get("activities", {})
    return {
        "today": today.isoformat(),
        "weekday": today.strftime("%A"),
        "now_local": now.strftime("%H:%M") if now.date() == today else None,
        "time_of_day": time_of_day(now.hour) if now.date() == today else None,
        "todays_activities": [{k: a.get(k) for k in ("start", "sport", "name", "duration_min", "distance_km", "avg_hr")}
                              for a in activities.values() if a.get("date") == today.isoformat()],
        "last_session": summary.get("last_session"),
        "athlete": config.get("athlete", {}),
        "availability": summary.get("availability") or config.get("availability", {}),
        "main_goals": config.get("goals"),
        "athlete_constraints": config.get("notes"),
        "heart_rate": summary["hr"],
        "events": [{k: v for k, v in e.items() if k != "phase_timeline"} for e in summary["events"]],
        "focus_event": summary["focus_event"],
        "fitness_now": summary["fitness"]["current"],
        "fitness_last_14d": summary["fitness"]["series"][-14:],
        "form_status": summary.get("form"),
        "weekly_volume_last_8w": summary["weekly_volume"][-8:],
        "recovery_trends": summary["recovery"],
        "patterns_last_8w": summary.get("patterns"),
        "heuristic_readiness": summary["readiness_heuristic"],
        "vo2max": summary["latest_vo2max"],
        "garmin_race_predictions": {k.replace("_s", ""): fmt_hms(v) for k, v in preds.items() if k.endswith("_s")},
        "daily_last_14d": _compact_daily(store.get("daily", {}), today, 14),
        "activities_last_28d": _compact_activities(activities, today, 28),
        "athlete_notes_last_7d": {d: n for d, n in notes.items() if d >= (today - timedelta(days=7)).isoformat()},
        "athlete_mood_last_28d": {d: m for d, m in (store.get("mood") or {}).items() if d >= (today - timedelta(days=28)).isoformat()},
        "athlete_fuel_last_28d": {d: f for d, f in (store.get("fuel") or {}).items() if d >= (today - timedelta(days=28)).isoformat()},
        "training_zones": summary.get("zones"),
        "target_metric_per_zone": summary.get("targets"),
        "illness_check": summary.get("illness"),
        "race_predictor": [{k: p.get(k) for k in ("event", "kind", "predicted", "goal", "diff_pct", "race_day", "race_day_range", "best",
                                                  "race_diff_pct", "status", "gain_pct", "needed_pct", "levers", "pace_per_km",
                                                  "goal_pace_per_km", "splits", "notes")} for p in summary.get("predictor") or []],
        "race_day_projection": {k: v for k, v in (summary.get("projection") or {}).items() if k != "days"} or None,
        "injury_risk": {k: v for k, v in (summary.get("injury") or {}).items() if k != "shoes"} or None,
        "running_shoes": [{k: s.get(k) for k in ("name", "km", "limit_km")} for s in (summary.get("injury") or {}).get("shoes") or []],
        "swim": {k: v for k, v in (summary.get("swim") or {}).items() if k != "recent"} or None,
        "bricks": summary.get("bricks"),
        "plan_adherence": _compact_adherence(summary.get("adherence")),
        "season_plan_next_8w": [w for w in ((summary.get("season") or {}).get("weeks") or []) if w["week"] >= (today - timedelta(days=today.weekday())).isoformat()][:8],
        "yesterdays_plan": prev.get("plan") if isinstance(prev, dict) else None,
        "athlete_chat_last_7d": [
            {"at": c.get("at"), "question": c.get("q"), "answer": (c.get("a") or "")[:800]}
            for c in store.get("chat") or [] if (c.get("at") or "") >= (today - timedelta(days=7)).isoformat() and c.get("a")
        ],
    }


DEFAULT_MODELS = {
    # Free-tier Gemini models in order of preference; the next one is tried when one is overloaded.
    "gemini": ["gemini-3.8-flash", "gemini-4-hydrogen", "gemini-3.6-flash"],
    "anthropic": ["claude-sonnet-5-5"],
}
API_KEY_ENV = {"gemini": "GEMINI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}
AI_ROUNDS = 3
AI_RETRY_WAIT_S = 60
AI_REQUEST_TIMEOUT_S = 150
AI_BUDGET_S = 12 * 60  # total time for all AI attempts; then the rule-based coach takes over
CHAT_BUDGET_S = 6 * 60


def _is_transient(exc: Exception) -> bool:
    """Overload / rate-limit / server errors worth retrying (free tiers hit these often)."""
    status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
    if status in (429, 500, 502, 503, 504, 529):
        return True
    text = f"{type(exc).__name__} {exc}".lower()
    return any(s in text for s in ("high demand", "overloaded", "unavailable", "servererror", "rate limit", "timeout"))


def select_provider(config: dict[str, Any]) -> str | None:
    """COACH_PROVIDER / coach.provider, or 'auto': first provider whose API key is set."""
    wanted = (os.getenv("COACH_PROVIDER") or config.get("coach", {}).get("provider") or "auto").lower()
    if wanted != "auto":
        return wanted if wanted in API_KEY_ENV and os.getenv(API_KEY_ENV[wanted]) else None
    return next((p for p, env in API_KEY_ENV.items() if os.getenv(env)), None)


def _strip_key(schema: Any, key: str) -> Any:
    if isinstance(schema, dict):
        return {k: _strip_key(v, key) for k, v in schema.items() if k != key}
    if isinstance(schema, list):
        return [_strip_key(v, key) for v in schema]
    return schema


def describe_error(exc: BaseException) -> str:
    """Short, user-facing reason why the AI did not answer."""
    budget = isinstance(exc, TimeoutError) and "budget" in str(exc)
    cause = exc.__cause__ if budget and exc.__cause__ else exc
    status = getattr(cause, "status_code", None) or getattr(cause, "status", None)
    text = str(cause).lower()
    if status == 429 or "rate limit" in text or "quota" in text:
        msg = "The free AI quota is used up (rate limit). Try again later, or enable billing for the Gemini key."
    elif status in (500, 502, 503, 504, 529) or "high demand" in text or "overloaded" in text or "unavailable" in text:
        msg = "The AI models are overloaded right now (free tier). Try again in a while."
    elif "timed out" in text or "timeout" in text:
        msg = "The AI did not answer in time."
    else:
        msg = f"{type(cause).__name__}: {str(cause)[:160]}"
    return msg + (" All models were tried until the time limit." if budget else "")


def _ask_anthropic(model: str, user_msg: str, system: str = SYSTEM_PROMPT, schema: dict | None = None) -> str:
    import anthropic

    response = anthropic.Anthropic().messages.create(
        model=model,
        max_tokens=16000,
        timeout=AI_REQUEST_TIMEOUT_S,
        system=system,
        messages=[{"role": "user", "content": user_msg}],
        output_config={"format": {"type": "json_schema", "schema": schema or COACH_SCHEMA}},
    )
    return "".join(block.text for block in response.content if getattr(block, "type", "") == "text")


def _ask_gemini(model: str, user_msg: str, system: str = SYSTEM_PROMPT, schema: dict | None = None) -> str:
    from google import genai
    from google.genai import types

    # Keep a reference: the client closes its HTTP session when garbage-collected.
    # No SDK-level retries: ai_coach fails over to the next model straight away.
    client = genai.Client(
        api_key=os.environ["GEMINI_API_KEY"],
        http_options=types.HttpOptions(timeout=AI_REQUEST_TIMEOUT_S * 1000,
                                       retry_options=types.HttpRetryOptions(attempts=1)),
    )
    interaction = client.interactions.create(
        model=model,
        system_instruction=system,
        input=user_msg,
        response_format={"type": "text", "mime_type": "application/json",
                          "schema": _strip_key(schema or COACH_SCHEMA, "additionalProperties")},
        store=False,
    )
    return interaction.output_text


def ai_coach(context: dict[str, Any], config: dict[str, Any], provider: str) -> dict[str, Any]:
    coach_cfg = config.get("coach", {})
    plan_days = int(coach_cfg.get("plan_days", 7))
    language = coach_cfg.get("language", "English")
    user_msg = (
        f"Here is my current data as JSON:\n\n{json.dumps(context, ensure_ascii=False, default=str)}\n\n"
        f"It is now {context.get('now_local') or 'early morning'} ({context.get('time_of_day') or 'morning'}) my local time. "
        f"Give feedback on my last session/day if useful. "
        f"Assess my readiness, name the single most important focus for the rest of today, prescribe today's session "
        f"({context['today']}, {context['weekday']}) plus an alternative in the other sport (ride if run, run if ride), "
        f"and a plan "
        f"for the next {plan_days} days starting tomorrow. Keep it consistent with yesterday's plan unless the data "
        f"says otherwise. Include recurring patterns you detect, health tips (sleep, nutrition, recovery, stress) "
        f"tailored to the data, warnings if any, and an outlook for each upcoming event. Language: {language}."
    )
    return _ask_with_failover(user_msg, config, provider, SYSTEM_PROMPT, COACH_SCHEMA, AI_BUDGET_S)


def ai_chat(context: dict[str, Any], question: str, config: dict[str, Any], provider: str) -> dict[str, Any]:
    language = config.get("coach", {}).get("language", "English")
    user_msg = (f"My current data and today's plan as JSON:\n\n{json.dumps(context, ensure_ascii=False, default=str)}\n\n"
                f"My question: {question}\n\nLanguage: {language}.")
    return _ask_with_failover(user_msg, config, provider, SYSTEM_PROMPT + CHAT_RULES, CHAT_SCHEMA, CHAT_BUDGET_S)


def _ask_with_failover(user_msg: str, config: dict[str, Any], provider: str, system: str, schema: dict, budget: float) -> dict[str, Any]:
    ask = _ask_gemini if provider == "gemini" else _ask_anthropic
    models = model_chain(config, provider)
    last_exc: Exception | None = None
    deadline = time.monotonic() + budget
    for round_no in range(1, AI_ROUNDS + 1):
        for model in models:
            if time.monotonic() > deadline:
                raise TimeoutError(f"AI time budget of {budget:.0f}s exhausted") from last_exc
            try:
                result = json.loads(ask(model, user_msg, system, schema))
                result["source"] = model
                return result
            except Exception as exc:  # noqa: BLE001
                if not _is_transient(exc):
                    raise
                last_exc = exc
                log.warning("AI model %s unavailable (round %d): %s", model, round_no, str(exc)[:200])
        if round_no < AI_ROUNDS and time.monotonic() + AI_RETRY_WAIT_S < deadline:
            time.sleep(AI_RETRY_WAIT_S)
    raise last_exc  # type: ignore[misc]


def model_chain(config: dict[str, Any], provider: str) -> list[str]:
    """Models to try in order; COACH_MODEL / coach.models.<provider> may be a list or comma-separated."""
    raw = os.getenv("COACH_MODEL") or (config.get("coach", {}).get("models") or {}).get(provider) or DEFAULT_MODELS[provider]
    items = raw if isinstance(raw, list) else str(raw).split(",")
    return [m.strip() for m in items if str(m).strip()]


def _rest_or(sport: str, title: str, minutes: int, intensity: str, structure: str, purpose: str, d: date) -> dict:
    return {
        "date": d.isoformat(), "sport": sport, "title": title, "duration_min": minutes,
        "intensity": intensity, "structure": structure, "purpose": purpose,
    }


FORM_FOCUS = {
    "overreaching": ["Two to three easy or rest days until form (TSB) is above -20", "Sleep 8+ h and eat enough carbs", "No intensity until Heart Rate Variability (HRV) is back at baseline"],
    "building": ["Keep the weekly load rise below ~10 %", "Protect the key session and keep the rest truly easy", "Prioritise sleep to absorb the load"],
    "detraining": ["Add one extra easy session or extend the long run by 10-15 min", "Get back to a consistent weekly rhythm", "Increase load gradually, max ~10 % per week"],
    "fresh": ["Use the freshness for a quality session (tempo or intervals)", "Step up weekly volume slightly", "Keep the long session in the plan"],
    "maintaining": ["Add a small stimulus: +10 % volume or one quality session", "Keep easy days easy", "Stay consistent - fitness comes from weeks, not single days"],
}


def _fallback_form(form: dict[str, Any] | None) -> dict[str, Any] | None:
    if not form:
        return None
    fuel = form.get("fuel_7d") or {}
    focus = list(FORM_FOCUS[form["state"]])
    if fuel.get("effect") == "limits":
        focus = ["Eat and drink enough every day, especially around training - it limits your progress right now"] + focus[:2]
    return {"summary": f"{form['meaning']} Fitness (CTL) {form['ctl_change_7d']:+} in 7 days and {form['ctl_change_28d']:+} in 28 days; "
                       f"form (TSB) {form['tsb']}." + (f" {fuel['note']}" if fuel.get("note") else ""), "focus_next_days": focus}


FEEDBACK_TAKEAWAY = {
    "too_hard": "Next easy session: cap heart rate at the top of endurance zone 2 - slow down or walk the hills, no exceptions.",
    "too_easy": "Next key session: hit the target zone in every interval - that is where the fitness comes from.",
    "mixed": "Next time execute the full planned session as written - or change the plan beforehand, not halfway through.",
    "unplanned": "Extra sessions only count if the key sessions stay fresh - keep the plan in charge.",
    "good": "Solid - now repeat this quality in every session this week.",
    "strong": "Textbook execution - this is the standard. Repeat it.",
}


def _fallback_feedback(ls: dict[str, Any] | None, today: date) -> dict[str, Any] | None:
    if not ls or not (ls.get("good") or ls.get("improve")):
        return None
    act = ls["activity"]
    d = date.fromisoformat(act["date"])
    when = "Today's" if d == today else "Yesterday's" if d == today - timedelta(days=1) else f"{d.strftime('%A')}'s"
    dist = f" {act['distance_km']} km" if act.get("distance_km") else f" {round(act.get('duration_min') or 0)} min"
    return {"about": f"{when}{dist} {act.get('sport') or 'session'} ({act.get('name') or ''})".replace(" ()", ""),
            "rating": ls["rating"], "execution_score": ls.get("execution_score") or 0,
            "well_done": " ".join(ls.get("good") or []), "to_improve": " ".join(ls.get("improve") or []),
            "technique_good": " ".join((ls.get("technique") or {}).get("good") or []),
            "technique_watch": " ".join((ls.get("technique") or {}).get("watch") or []),
            "takeaway": FEEDBACK_TAKEAWAY.get(ls["rating"], "")}


def fallback_coach(summary: dict[str, Any], today: date, reason: str) -> dict[str, Any]:
    """Deterministic advice when the AI is unavailable."""
    score = summary["readiness_heuristic"]
    flags = summary["recovery"]["flags"]
    status = "green" if score >= 65 and not flags else "amber" if score >= 40 else "red"
    if (summary.get("illness") or {}).get("level") == "high":
        status = "red"
    rest_hr, max_hr = summary["hr"]["rest"], summary["hr"]["max"]
    zone2 = next((z for z in ((summary.get("zones") or {}).get("run") or {}).get("hr") or [] if z["zone"] == "Z2"), None)
    z2 = (f"{zone2['lo']}-{zone2['hi']} bpm" if zone2 else
          f"{int(rest_hr + 0.6 * (max_hr - rest_hr))}-{int(rest_hr + 0.7 * (max_hr - rest_hr))} bpm")
    rest_day = today.strftime("%A") in ((summary.get("availability") or {}).get("rest_days") or [])
    if status == "red":
        today_w = _rest_or("rest", "Rest day", 0, "rest", "Full rest, light walk and mobility if you like.", "Recover; signals are suppressed.", today)
    elif rest_day:
        today_w = _rest_or("rest", "Scheduled rest day", 0, "rest", "Full rest - gentle walk or mobility if you like.",
                           "Your scheduled rest day: absorb the training of the last days.", today)
    elif status == "amber":
        today_w = _rest_or("run", "Easy aerobic run", 40, "easy", f"40 min easy, heart rate {z2}.", "Maintain aerobic stimulus with low stress.", today)
    else:
        today_w = _rest_or("run", "Aerobic run + strides", 55, "easy", f"45 min at heart rate {z2}, then 6x20 s strides, 5 min cool-down.", "Aerobic base and economy.", today)
    if status == "red":
        focus = {"title": "Recover: rest and sleep 8+ h tonight", "why": "; ".join(flags) or f"Readiness only {score}.",
                 "actions": ["Skip hard training today", "Eat enough carbs and protein", "Lights out 30 min earlier"]}
    elif rest_day:
        focus = {"title": "Rest day: recover and prepare the next sessions", "why": "Scheduled rest day in your settings.",
                 "actions": ["No training today", "Eat and drink well", "Go to bed on time"]}
    elif status == "amber":
        focus = {"title": "Keep it easy and bank sleep", "why": "; ".join(flags) or f"Readiness {score} is moderate.",
                 "actions": [f"Stay in zone 2 ({z2})", "No intensity today", "Aim for 8 h in bed"]}
    else:
        focus = {"title": "Execute today's session as planned", "why": f"Readiness {score} with no negative recovery signals.",
                 "actions": [f"{today_w['title']} at {z2}", "Refuel within 30 min after training", "Consistent bedtime"]}
    ls = summary.get("last_session")
    done = bool(ls and ls.get("is_today") and ls.get("plan_status") in ("hit", "partial", "extra", "none", None))
    if done:
        act = ls["activity"]
        sport = act.get("sport") if act.get("sport") in SPORT_ENUM else "mobility"
        today_w = _rest_or(sport, f"Done: {act.get('name') or sport}", round(act.get("duration_min") or 0), "recovery",
                           "Session done - easy walk or mobility only.", "Today's training is done; recover from it.", today)
        focus = {"title": "Recover from today's session", "why": "Today's training is done; adaptation happens during recovery.",
                 "actions": ["Eat a meal with carbs and protein", "Drink enough", "Go to bed on time"]}
    patterns = (summary.get("patterns") or {}).get("findings") or []
    indoor = "Indoor " if (summary.get("availability") or {}).get("bike_indoor") else ""
    if today_w["sport"] == "run":
        alt = _rest_or("bike", f"{indoor}Endurance ride (instead of the run)".capitalize(), round(today_w["duration_min"] * 1.4), today_w["intensity"],
                       f"{round(today_w['duration_min'] * 1.4)} min steady spin at heart rate {z2}, cadence 85-95.",
                       "Same aerobic stimulus without running impact.", today)
    elif today_w["sport"] == "rest":
        alt = _rest_or("bike", f"{indoor}Recovery spin".capitalize(), 30, "recovery", "30 min very easy spin, heart rate below zone 2.", "Promote blood flow if you feel like moving.", today)
    else:
        alt = _rest_or("run", "Easy run (instead of the ride)", max(30, round(today_w["duration_min"] * 0.7)), "easy",
                       f"{max(30, round(today_w['duration_min'] * 0.7))} min easy at heart rate {z2}.", "Aerobic stimulus in less time.", today)
    if done:
        alt = _rest_or("mobility", "Mobility and stretching", 15, "recovery", "15 min gentle mobility and stretching.",
                       "Loosen up after today's session.", today)
    return {
        "headline": f"Rule-based guidance (AI unavailable: {reason})",
        "today_focus": focus,
        "readiness": {"score": score, "status": status, "summary": "; ".join(flags) or "No negative recovery signals detected."},
        "today": today_w,
        "today_alternative": alt,
        "plan": [],
        "weekly_focus": f"Focus event: {(summary.get('focus_event') or {}).get('name', 'n/a')} - phase {(summary.get('focus_event') or {}).get('phase', 'n/a')}.",
        "health_tips": [{"category": "sleep", "tip": "Aim for 7.5-9 h of sleep; consistent bed and wake times."}],
        "warnings": flags,
        "patterns": patterns,
        "race_outlook": [],
        "form": _fallback_form(summary.get("form")),
        "feedback": _fallback_feedback(ls, today),
        "source": "fallback",
    }
