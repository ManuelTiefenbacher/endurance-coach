"""Synthetic data so the dashboard can be previewed without a Garmin account."""

from __future__ import annotations

import math
import random
from datetime import date, timedelta
from typing import Any

WEEK_TEMPLATE = [  # (sport, minutes, avg_hr, label) per weekday Mon..Sun
    None,
    ("run", 60, 150, "Tempo run"),
    ("swim", 45, 135, "Endurance swim"),
    ("run", 50, 140, "Easy run"),
    ("strength", 40, 115, "Strength"),
    ("bike", 120, 135, "Long ride"),
    ("run", 110, 145, "Long run"),
]


def generate(days: int = 150, today: date | None = None, seed: int = 7) -> dict[str, Any]:
    rnd = random.Random(seed)
    today = today or date.today()
    daily: dict[str, dict] = {}
    activities: dict[str, dict] = {}
    for i in range(days, -1, -1):
        d = today - timedelta(days=i)
        progress = 1 - i / days
        fatigue = 6 * math.sin(i / 5)
        wd = d.weekday()
        bed = 22 * 60 + 40 + rnd.randint(-25, 25) + (80 if wd in (5, 6) else 0)  # late nights before Sat/Sun
        hourly = [None if h < 6 else max(5, round(18 + (30 if 9 <= h <= 11 or 14 <= h <= 16 else 0)
                                                  + (12 if wd < 5 and h >= 20 else 0) + rnd.uniform(-8, 8)))
                  for h in range(24)]
        daily[d.isoformat()] = {
            "rhr": round(52 - 4 * progress + fatigue / 3 + rnd.uniform(-1.5, 1.5)),
            "hrv": round(58 + 8 * progress - fatigue + rnd.uniform(-4, 4)),
            "hrv_status": "BALANCED",
            "sleep_h": round(rnd.uniform(6.2, 8.6) - (1.0 if wd == 0 else 0), 2),
            "sleep_start": f"{(bed // 60) % 24:02d}:{bed % 60:02d}",
            "stress_hourly": hourly,
            "sleep_deep_h": round(rnd.uniform(1.0, 1.8), 2),
            "sleep_rem_h": round(rnd.uniform(1.2, 2.0), 2),
            "sleep_score": rnd.randint(62, 92),
            "stress_avg": rnd.randint(20, 42),
            "bb_high": rnd.randint(60, 98),
            "bb_low": rnd.randint(5, 30),
            "steps": rnd.randint(6000, 16000),
            "readiness": rnd.randint(40, 90),
            "vo2max_run": round(52 + 3 * progress, 1),
            "vo2max_bike": round(50 + 2 * progress, 1),
            "training_status": "PRODUCTIVE_1",
            "resp_avg": round(14 + rnd.uniform(-0.6, 0.6), 1),
        }
        tpl = WEEK_TEMPLATE[d.weekday()]
        if tpl and rnd.random() > 0.08:
            sport, minutes, hr, label = tpl
            minutes = round(minutes * (0.75 + 0.4 * progress) * rnd.uniform(0.9, 1.1))
            speed = {"run": 3.3, "bike": 8.3, "swim": 0.75}.get(sport)
            pace = None
            if speed:
                pace = round({"run": 1000 / speed / 60, "swim": 100 / speed / 60, "bike": speed * 3.6}[sport], 2)
            act_id = f"demo{d.isoformat()}"
            activities[act_id] = {
                "id": act_id, "date": d.isoformat(), "start": f"{d.isoformat()} 07:00:00", "name": label,
                "type": {"run": "running", "bike": "road_biking", "swim": "lap_swimming"}.get(sport, "strength_training"),
                "sport": sport, "duration_min": minutes,
                "distance_km": round(speed * minutes * 60 / 1000, 2) if speed else None,
                "pace": pace, "avg_hr": hr + rnd.randint(-5, 5), "max_hr": hr + 25,
                "training_load": round(minutes * (hr - 100) / 25 * rnd.uniform(0.9, 1.1), 1),
                "aerobic_te": round(rnd.uniform(2.5, 4.2), 1), "te_label": "AEROBIC_BASE",
                "cadence": {"run": rnd.randint(168, 178), "bike": rnd.randint(80, 92)}.get(sport),
                "gct_ms": rnd.randint(238, 256) if sport == "run" else None,
                "gct_balance": round(rnd.uniform(49.3, 50.9), 1) if sport == "run" else None,
                "stride_cm": rnd.randint(108, 118) if sport == "run" else None,
                "vert_ratio": round(rnd.uniform(7.4, 8.4), 1) if sport == "run" else None,
                "swolf": rnd.randint(38, 44) if sport == "swim" else None,
            }
            activities[act_id] = {k: v for k, v in activities[act_id].items() if v is not None}
    return {
        "daily": daily,
        "activities": activities,
        "race_predictions": {"5k_s": 1185, "10k_s": 2480, "half_s": 5460, "marathon_s": 11580},
        "race_prediction_history": {
            (today - timedelta(days=i)).isoformat(): {
                "5k_s": round(1185 + i * 0.9), "10k_s": round(2480 + i * 2), "half_s": round(5460 + i * 4.5 + rnd.uniform(-20, 20)),
                "marathon_s": round(11580 + i * 11 + rnd.uniform(-60, 60)),
            } for i in range(120, -1, -1)
        },
        "outlook_history": {
            (today - timedelta(days=i)).isoformat(): [
                {"event": "Vienna City Marathon", "on_track": "behind" if i > 70 else "on track"},
                {"event": "Moet Triathlon 70.3", "on_track": "too early to tell" if i > 30 else "on track"},
            ] for i in range(60, 0, -1)
        },
        "notes": {today.isoformat(): "Demo mode - synthetic data."},
        "coach_history": {
            (today - timedelta(days=i)).isoformat(): {
                "headline": "Demo plan", "source": "demo",
                "today": ({"date": (today - timedelta(days=i)).isoformat(), "sport": tpl[0], "title": tpl[3], "duration_min": tpl[1],
                           "intensity": "easy", "structure": "", "purpose": ""} if (tpl := WEEK_TEMPLATE[(today - timedelta(days=i)).weekday()])
                          else {"date": (today - timedelta(days=i)).isoformat(), "sport": "rest", "title": "Rest day", "duration_min": 0,
                                "intensity": "rest", "structure": "", "purpose": ""}),
            } for i in range(21, 0, -1)
        },
        "fuel": {(today - timedelta(days=i)).isoformat(): {"food": ("right", "right", "too_little", "right", "unhealthy", "too_much")[i % 6],
                                                       "drink": ("right", "too_little", "right", "nothing", "right")[i % 5]} for i in range(40, -1, -1) if i % 4},
        "mood": {(today - timedelta(days=i)).isoformat(): 2 + (i * 7 + i // 5) % 4 for i in range(60, -1, -1) if i % 3},
    }
