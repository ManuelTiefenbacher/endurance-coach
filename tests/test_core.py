from datetime import date

import pytest

from coach import crypto, metrics
from coach.garmin import extract_activity, extract_daily, extract_thresholds


def test_crypto_roundtrip_and_wrong_password():
    env = crypto.encrypt_json({"hrv": 61, "note": "müde"}, "s3cret", iterations=1000)
    assert crypto.decrypt_json(env, "s3cret") == {"hrv": 61, "note": "müde"}
    with pytest.raises(Exception):
        crypto.decrypt_json(env, "wrong")


@pytest.mark.parametrize(
    "key,sport",
    [("treadmill_running", "run"), ("virtual_ride", "bike"), ("open_water_swimming", "swim"),
     ("strength_training", "strength"), ("hiking", "other")],
)
def test_classify_sport(key, sport):
    assert metrics.classify_sport(key) == sport


def test_fitness_series_ctl_atl_tsb():
    loads = {"2026-01-01": 100.0}
    s = metrics.fitness_series(loads, date(2026, 1, 1), date(2026, 1, 3))
    assert s[0]["ctl"] == pytest.approx(100 / 42, abs=0.05)
    assert s[0]["atl"] == pytest.approx(100 / 7, abs=0.05)
    assert s[0]["tsb"] == 0  # form uses the previous day's values
    assert s[1]["tsb"] == pytest.approx(s[0]["ctl"] - s[0]["atl"], abs=0.05)


def test_activity_load_falls_back_to_trimp():
    act = {"duration_min": 60, "avg_hr": 150}
    assert metrics.activity_load({"training_load": 88}, 50, 190) == 88
    assert 60 < metrics.activity_load(act, 50, 190) < 150


def test_training_phase_and_goal_pace():
    events = metrics.event_status(
        [{"name": "VCM", "date": date(2027, 4, 18), "sport": "run", "distance": "marathon", "goal_time": "3:10:00"}],
        date(2026, 12, 6),
    )
    assert events[0]["phase"] == "base"
    assert events[0]["goal_pace_per_km"] == "4:30"
    assert metrics.training_phase(10, "run") == "taper"
    assert metrics.training_phase(10, "triathlon") == "taper"
    assert metrics.training_phase(20, "triathlon") == "race-specific / peak"
    assert metrics.training_phase(-3, "run") == "post-race recovery"


def test_event_phase_timeline_and_guide():
    ev = metrics.event_status(
        [{"name": "Moet 70.3", "date": "2027-08-29", "distance": "70.3"}], date(2027, 7, 10))[0]
    assert ev["sport"] == "tri" and ev["phase"] == "race-specific / peak"
    tl = {p["phase"]: p for p in ev["phase_timeline"]}
    assert tl["build"]["start"] == "2027-05-09" and tl["taper"]["start"] == "2027-08-15"  # 16 weeks / 14 days out
    assert ev["next_phase"] == {"phase": "taper", "start": "2027-08-15", "days": 36}
    assert any("brick" in f.lower() for f in ev["phase_guide"]["focus"]) and ev["phase_guide"]["benefit"]


def test_recovery_flags_detect_suppressed_hrv_and_high_rhr():
    today = date(2026, 3, 1)
    daily = {}
    for i in range(28):
        d = date.fromordinal(today.toordinal() - i).isoformat()
        recent = i < 7
        daily[d] = {"hrv": 45 if recent else 65, "rhr": 58 if recent else 50, "sleep_h": 7.5}
    flags = metrics.recovery_trends(daily, today)["flags"]
    assert any("HRV" in f for f in flags)
    assert any("Resting heart rate (RHR)" in f for f in flags)


def test_weekly_volume_buckets_by_iso_week():
    acts = [
        {"date": "2026-12-01", "sport": "run", "duration_min": 60, "distance_km": 12},
        {"date": "2026-12-06", "sport": "bike", "duration_min": 120, "distance_km": 60},
        {"date": "2026-11-20", "sport": "run", "duration_min": 30, "distance_km": 6},
    ]
    weeks = metrics.weekly_volume(acts, date(2026, 12, 6), weeks=2)
    assert [w["week"] for w in weeks] == ["2026-11-23", "2026-11-30"]
    assert weeks[1]["run"]["km"] == 12 and weeks[1]["bike"]["hours"] == 2
    assert weeks[1]["total_hours"] == 3


def test_extract_daily_from_garmin_shapes():
    rec = extract_daily(
        stats={"restingHeartRate": 48, "totalSteps": 9000, "bodyBatteryHighestValue": 88},
        sleep={"dailySleepDTO": {"sleepTimeSeconds": 27000, "deepSleepSeconds": 5400, "sleepScores": {"overall": {"value": 82}}}},
        hrv={"hrvSummary": {"lastNightAvg": 62, "weeklyAvg": 60, "status": "BALANCED", "baseline": {"balancedLow": 55}}},
        readiness=[{"score": 74, "level": "HIGH", "recoveryTime": 600}],
        training_status={
            "mostRecentVO2Max": {"generic": {"vo2MaxPreciseValue": 54.2}},
            "mostRecentTrainingStatus": {"latestTrainingStatusData": {"123": {
                "primaryTrainingDevice": True, "trainingStatusFeedbackPhrase": "PRODUCTIVE_1",
                "acuteTrainingLoadDTO": {"dailyTrainingLoadAcute": 500, "dailyTrainingLoadChronic": 450}}}},
        },
    )
    assert rec["rhr"] == 48 and rec["sleep_h"] == 7.5 and rec["sleep_score"] == 82
    assert rec["hrv"] == 62 and rec["hrv_status"] == "BALANCED"
    assert rec["readiness"] == 74 and rec["recovery_time_h"] == 10
    assert rec["vo2max_run"] == 54.2 and rec["training_status"] == "PRODUCTIVE_1"
    assert extract_daily() == {}


def test_race_prediction_history_and_outlook_log():
    from coach.garmin import extract_race_prediction_history
    from coach.pipeline import record_outlook

    hist = extract_race_prediction_history([
        {"calendarDate": "2026-12-05", "timeMarathon": 11600, "timeHalfMarathon": 5500},
        {"calendarDate": "2026-12-06", "timeMarathon": 11580}, {"bogus": 1},
    ])
    assert hist == {"2026-12-05": {"marathon_s": 11600, "half_s": 5500}, "2026-12-06": {"marathon_s": 11580}}
    store = {"coach_history": {
        "2026-12-05": {"source": "gemini-x", "race_outlook": [{"event": "VCM", "on_track": "behind", "assessment": "..."}]},
        "2026-12-06": {"source": "fallback", "race_outlook": []},
    }}
    record_outlook(store)
    assert store["outlook_history"] == {"2026-12-05": [{"event": "VCM", "on_track": "behind"}]}


def test_extract_daily_stress_by_hour_and_bedtime():
    # 1 h GMT -> local offset; samples at 08:00 and 08:03 GMT = 09 h local; negative values are activity/no data
    base = 1_765_000_800_000 - (1_765_000_800_000 % 86_400_000) + 8 * 3_600_000
    stress = {"startTimestampGMT": "2026-12-05T23:00:00.0", "startTimestampLocal": "2026-12-06T00:00:00.0",
              "stressValuesArray": [[base, 40], [base + 180_000, 60], [base + 3_600_000, -1]]}
    bed_ms = 1_765_000_800_000 - (1_765_000_800_000 % 86_400_000) + 22 * 3_600_000 + 45 * 60_000
    rec = extract_daily(stress=stress, sleep={"dailySleepDTO": {"sleepTimeSeconds": 25000, "sleepStartTimestampLocal": bed_ms}})
    assert rec["stress_hourly"][9] == 50 and rec["stress_hourly"][10] is None
    assert rec["sleep_start"] == "22:45"


def test_detect_patterns_weekday_and_time_of_day():
    today = date(2026, 12, 7)  # Monday
    daily = {}
    for i in range(1, 57):
        d = today - metrics.timedelta(days=i)
        hourly = [None] * 7 + [20] * 17
        hourly[15] = hourly[16] = 60
        daily[d.isoformat()] = {"sleep_h": 6.0 if d.weekday() == 0 else 7.5, "hrv": 60, "stress_hourly": hourly}
    p = metrics.detect_patterns(daily, {}, today)
    text = " ".join(f["finding"] for f in p["findings"])
    assert "nights before Mon" in text and "15-17 h" in text
    assert p["weekday"]["sleep_h"][0] == 6.0 and p["stress_by_hour"][15] == 60


def test_fallback_coach_has_focus_and_patterns():
    from coach import ai, demo
    from coach.pipeline import load_config

    today = date(2026, 12, 6)
    summary = metrics.build_summary(demo.generate(today=today), load_config(), today)
    fb = ai.fallback_coach(summary, today, "test")
    assert fb["today_focus"]["title"] and fb["today_focus"]["actions"]
    assert fb["patterns"] == summary["patterns"]["findings"] and fb["patterns"]
    alt = fb["today_alternative"]
    assert alt["date"] == fb["today"]["date"] and alt["duration_min"] > 0
    assert set(ai.WORKOUT_SCHEMA["required"]) <= set(alt)
    # demo data has a session done today -> recover instead of prescribing it again
    assert summary["last_session"]["is_today"] and fb["today"]["title"].startswith("Done:") and alt["sport"] == "mobility"
    summary["last_session"] = None
    fb = ai.fallback_coach(summary, today, "test")
    assert fb["today_alternative"]["sport"] == ("bike" if fb["today"]["sport"] in ("run", "rest") else "run")

def test_ai_coach_parses_structured_response(monkeypatch):
    import json
    import sys
    import types

    from coach import ai, demo

    today = date(2026, 12, 6)
    store = demo.generate(days=60, today=today)
    summary = metrics.build_summary(store, {"events": []}, today)
    context = ai.build_context(store, summary, {}, today)
    json.dumps(context)  # must be serializable

    payload = {"headline": "Good to go", "readiness": {"score": 80, "status": "green", "summary": "ok"}}
    captured = {}

    class FakeMessages:
        def create(self, **kwargs):
            captured.update(kwargs)
            block = types.SimpleNamespace(type="text", text=json.dumps(payload))
            return types.SimpleNamespace(content=[types.SimpleNamespace(type="thinking"), block])

    fake = types.SimpleNamespace(Anthropic=lambda: types.SimpleNamespace(messages=FakeMessages()))
    monkeypatch.setitem(sys.modules, "anthropic", fake)
    monkeypatch.delenv("COACH_MODEL", raising=False)

    result = ai.ai_coach(context, {"coach": {"models": {"anthropic": "claude-test"}}}, "anthropic")
    assert result["headline"] == "Good to go" and result["source"] == "claude-test"
    assert captured["output_config"]["format"]["schema"] is ai.COACH_SCHEMA


def test_ai_coach_gemini(monkeypatch):
    import json
    import sys
    import types

    from coach import ai

    captured = {}

    class FakeInteractions:
        def create(self, **kwargs):
            captured.update(kwargs)
            return types.SimpleNamespace(output_text=json.dumps({"headline": "Hi"}))

    genai = types.SimpleNamespace(
        Client=lambda api_key, http_options: types.SimpleNamespace(interactions=FakeInteractions()),
        types=types.SimpleNamespace(HttpOptions=dict, HttpRetryOptions=dict),
    )
    monkeypatch.setitem(sys.modules, "google", types.SimpleNamespace(genai=genai))
    monkeypatch.setitem(sys.modules, "google.genai", genai)
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.delenv("COACH_MODEL", raising=False)

    result = ai.ai_coach({"today": "2026-12-06", "weekday": "Sunday"}, {}, "gemini")
    assert result == {"headline": "Hi", "source": "gemini-3.8-flash"}
    assert captured["store"] is False and captured["system_instruction"] == ai.SYSTEM_PROMPT
    assert "additionalProperties" not in json.dumps(captured["response_format"]["schema"])


def test_ai_coach_retries_transient_errors(monkeypatch):
    from coach import ai

    calls = []

    def flaky(model, msg, *rest):
        calls.append(model)
        if len(calls) < 3:
            raise RuntimeError("503 model is currently experiencing high demand")
        return '{"headline": "ok"}'

    monkeypatch.setattr(ai, "_ask_gemini", flaky)
    monkeypatch.setattr(ai.time, "sleep", lambda s: None)
    assert ai.ai_coach({"today": "x", "weekday": "y"}, {}, "gemini")["headline"] == "ok" and len(calls) == 3

    monkeypatch.setattr(ai, "_ask_gemini", lambda m, u, *r: (_ for _ in ()).throw(ValueError("bad schema")))
    try:
        ai.ai_coach({"today": "x", "weekday": "y"}, {}, "gemini")
        raise AssertionError("expected ValueError")
    except ValueError:
        pass


def test_select_provider(monkeypatch):
    from coach import ai

    for env in ("COACH_PROVIDER", "GEMINI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    assert ai.select_provider({}) is None
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")
    assert ai.select_provider({}) == "anthropic"
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    assert ai.select_provider({}) == "gemini"
    assert ai.select_provider({"coach": {"provider": "anthropic"}}) == "anthropic"
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert ai.select_provider({"coach": {"provider": "anthropic"}}) is None


def test_extract_activity_run_pace():
    act = extract_activity({
        "activityId": 1, "activityName": "Easy", "startTimeLocal": "2026-12-05 07:00:00",
        "activityType": {"typeKey": "running"}, "distance": 10000, "duration": 3000, "averageSpeed": 3.3333,
        "averageHR": 140, "activityTrainingLoad": 80.4,
    })
    assert act["sport"] == "run" and act["date"] == "2026-12-05"
    assert act["pace"] == 5.0 and act["distance_km"] == 10 and act["duration_min"] == 50


def test_dashboard_note_and_dispatch_token(tmp_path, monkeypatch):
    import json

    from coach import pipeline

    monkeypatch.setenv("DASHBOARD_PASSWORD", "pw")
    monkeypatch.setenv("DISPATCH_TOKEN", "github_pat_x")
    monkeypatch.setenv("GITHUB_REPOSITORY", "me/coach")
    monkeypatch.setattr(pipeline, "DATA_DIR", tmp_path)
    user = pipeline.primary_user()
    note_enc = json.dumps(crypto.encrypt_json({"note": "legs sore", "mood": "2"}, "pw", iterations=1000))
    site = tmp_path / "site"
    assert pipeline.main(["--demo", "--no-ai", "--user", user, "--today", "2026-12-06", "--note-enc", note_enc, "--site", str(site)]) == 0
    store = crypto.load_encrypted(tmp_path / user / "demo-store.enc", "pw")
    assert store["notes"]["2026-12-06"] == "legs sore"
    assert store["mood"]["2026-12-06"] == 2
    assert pipeline.parse_mood(9) is None and pipeline.parse_mood(None) is None
    assert crypto.load_encrypted(site / "u" / user / "dispatch.enc", "pw") == {"token": "github_pat_x", "repo": "me/coach"}
    assert "app.js?v=" in (site / "index.html").read_text(encoding="utf-8")


def test_ai_coach_respects_time_budget(monkeypatch):
    from coach import ai

    calls = []
    monkeypatch.setattr(ai, "AI_BUDGET_S", -1)
    monkeypatch.setattr(ai, "_ask_gemini", lambda *a: calls.append(a))
    with pytest.raises(TimeoutError):
        ai.ai_coach({"today": "2026-12-06", "weekday": "Sunday"}, {}, "gemini")
    assert not calls

def test_describe_error_is_user_friendly():
    from coach import ai

    assert "overloaded" in ai.describe_error(RuntimeError("503 UNAVAILABLE high demand"))
    assert "quota" in ai.describe_error(RuntimeError("429 RESOURCE_EXHAUSTED quota"))
    try:
        try:
            raise RuntimeError("503 high demand")
        except RuntimeError as inner:
            raise TimeoutError("AI time budget of 60s exhausted") from inner
    except TimeoutError as exc:
        msg = ai.describe_error(exc)
    assert "overloaded" in msg and "time limit" in msg


def test_chat_answer_is_stored_and_plan_unchanged(monkeypatch):
    from coach import ai, pipeline

    seen = {}

    def fake_chat(context, question, config, provider):
        seen.update(context=context, question=question)
        return {"answer": "Do a 20 min easy run.", "sessions": [], "source": "gemini-x"}

    monkeypatch.setattr(ai, "select_provider", lambda c: "gemini")
    monkeypatch.setattr(ai, "ai_chat", fake_chat)
    coach = {"today": {"title": "Intervals"}, "plan": [{"title": "Long run"}]}
    store = {"coach": coach, "summary": {}, "chat": []}
    entry = pipeline.answer_chat(store, {}, date(2026, 5, 4), {"q": "I cannot train today", "id": "c1"}, use_ai=True)
    assert entry["a"].startswith("Do a") and entry["error"] is None and store["chat"][-1]["id"] == "c1"
    assert seen["context"]["current_coach"]["today"]["title"] == "Intervals" and store["coach"] is coach

    monkeypatch.setattr(ai, "ai_chat", lambda *a: (_ for _ in ()).throw(RuntimeError("429 quota")))
    entry = pipeline.answer_chat(store, {}, date(2026, 5, 4), {"q": "again", "id": "c2"}, use_ai=True)
    assert entry["a"] is None and "quota" in entry["error"] and len(store["chat"]) == 2


def test_garmin_workout_from_structure():
    from coach.garmin_workout import build_workout

    w = build_workout({"sport": "run", "intensity": "threshold", "duration_min": 65, "title": "Threshold",
                       "structure": "15 min warm-up\n5x6 min @ 4:15-4:20/km, 2 min jog\n10 min cool-down"})
    steps = w["workoutSegments"][0]["workoutSteps"]
    assert w["sportType"]["sportTypeKey"] == "running"
    assert [s["stepType"]["stepTypeKey"] for s in steps] == ["warmup", "repeat", "cooldown"]
    work, rec = steps[1]["workoutSteps"]
    assert steps[1]["numberOfIterations"] == 5 and work["endConditionValue"] == 360 and rec["endConditionValue"] == 120
    assert work["targetType"]["workoutTargetTypeKey"] == "pace.zone" and work["targetValueOne"] < work["targetValueTwo"]
    easy = build_workout({"sport": "bike", "intensity": "easy", "duration_min": 60, "title": "Spin", "structure": "Easy spin"},
                         {"max": 190, "rest": 50})["workoutSegments"][0]["workoutSteps"]
    assert len(easy) == 1 and easy[0]["targetType"]["workoutTargetTypeKey"] == "heart.rate.zone" and easy[0]["targetValueOne"] == 134


def test_send_to_garmin_schedules_and_replaces(monkeypatch):
    from coach import pipeline

    calls = []

    class Fake:
        def upload_workout(self, payload):
            calls.append(("upload", payload["workoutName"]))
            return {"workoutId": 11 + len(calls)}

        def schedule_workout(self, wid, day):
            calls.append(("schedule", wid, day))

        def delete_workout(self, wid):
            calls.append(("delete", wid))

    w = {"date": "2026-05-01", "sport": "run", "title": "Easy", "duration_min": 40, "intensity": "easy", "structure": "", "purpose": ""}
    store = {}
    e = pipeline.send_to_garmin(store, date(2026, 5, 4), {"id": "a", "key": "k", "workout": w}, client_factory=Fake)
    assert e["error"] is None and e["date"] == "2026-05-04" and calls[1] == ("schedule", 12, "2026-05-04")
    pipeline.send_to_garmin(store, date(2026, 5, 4), {"id": "b", "key": "k", "workout": w}, client_factory=Fake)
    assert ("delete", 12) in calls and store["garmin_push"]["k"]["id"] == "b"
    bad = pipeline.send_to_garmin(store, date(2026, 5, 4), {"id": "c", "key": "r", "workout": {**w, "sport": "rest"}}, client_factory=Fake)
    assert "cannot be sent" in bad["error"]


def test_form_status_states():
    def series(ctls, tsb=-5):
        return [{"date": str(i), "ctl": c, "atl": c + 5, "tsb": tsb, "load": 50} for i, c in enumerate(ctls)]

    assert metrics.form_status(series([40 + i * 0.3 for i in range(30)]), {})["state"] == "building"
    assert metrics.form_status(series([50 - i * 0.3 for i in range(30)]), {})["state"] == "detraining"
    assert metrics.form_status(series([50] * 30, tsb=-30), {})["state"] == "overreaching"
    f = metrics.form_status(series([50] * 30, tsb=12), {"metrics": {"hrv": {"d7": 55, "d28": 60}}})
    assert f["state"] == "fresh" and f["hrv_vs_baseline_pct"] == -8.3 and f["ctl_change_7d"] == 0


def test_users_have_separate_data_and_secrets(tmp_path, monkeypatch):
    import json

    from coach import pipeline

    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "max.yaml").write_text("primary: true\nathlete: {name: Max}\n", encoding="utf-8")
    (cfg / "anna.yaml").write_text("athlete: {name: Anna}\n", encoding="utf-8")
    (cfg / "_template.yaml").write_text("athlete: {}\n", encoding="utf-8")
    monkeypatch.setattr(pipeline, "CONFIG_DIR", cfg)
    monkeypatch.setattr(pipeline, "DATA_DIR", tmp_path / "data")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "pw-max")  # plain name: only for the primary user
    monkeypatch.setenv("DASHBOARD_PASSWORD_ANNA", "pw-anna")
    monkeypatch.delenv("DISPATCH_TOKEN", raising=False)
    assert pipeline.list_users() == ["anna", "max"] and pipeline.primary_user() == "max"

    note = json.dumps(crypto.encrypt_json({"note": "tired"}, "pw-anna", iterations=1000))
    assert pipeline.main(["--demo", "--no-ai", "--today", "2026-12-06", "--note-enc", note]) == 2  # --user required
    site = tmp_path / "site"
    assert pipeline.main(["--demo", "--no-ai", "--today", "2026-12-06", "--user", "Anna", "--note-enc", note, "--site", str(site)]) == 0
    assert crypto.load_encrypted(site / "u" / "anna" / "store.enc", "pw-anna")["notes"]["2026-12-06"] == "tired"
    assert not (site / "u" / "max").exists()
    assert pipeline.main(["--demo", "--no-ai", "--today", "2026-12-06", "--site", str(site)]) == 0  # daily run: everyone
    assert crypto.load_encrypted(site / "u" / "max" / "store.enc", "pw-max")["config"]["user"] == "max"
    assert pipeline.main(["--demo", "--no-ai", "--user", "nobody"]) == 2


def _base_daily(today, days=30, **over):
    from datetime import timedelta
    d = {}
    for i in range(days):
        d[(today - timedelta(days=i)).isoformat()] = {"rhr": 48, "hrv": 70, "resp_avg": 14.0, "stress_avg": 25, "sleep_score": 80}
    for i in range(2):
        d[(today - timedelta(days=i)).isoformat()].update(over)
    return d


def test_illness_check_flags_rhr_up_and_hrv_down_but_not_cold_weather():
    today = date(2026, 12, 7)
    high = metrics.illness_check(_base_daily(today, rhr=55, hrv=55, resp_avg=15.5), {}, today)
    assert high["level"] == "high" and any("Resting heart rate" in s for s in high["signals"])
    calm = metrics.illness_check(_base_daily(today), {today.isoformat(): "Long run in cold weather, felt great"}, today)
    assert calm["level"] == "low"
    noted = metrics.illness_check(_base_daily(today, rhr=52), {today.isoformat(): "I think I caught a cold"}, today)
    assert noted["level"] in ("elevated", "high")


def test_plan_adherence_hit_partial_missed_and_rest():
    today = date(2026, 12, 7)
    plan = lambda d, sport, mins: {"today": {"date": d, "sport": sport, "title": sport, "duration_min": mins}}
    hist = {"2026-12-03": plan("2026-12-03", "run", 60), "2026-12-04": plan("2026-12-04", "bike", 90),
            "2026-12-05": plan("2026-12-05", "swim", 45), "2026-12-06": plan("2026-12-06", "rest", 0)}
    acts = [{"date": "2026-12-03", "sport": "run", "duration_min": 62}, {"date": "2026-12-04", "sport": "bike", "duration_min": 40}]
    adh = metrics.plan_adherence(hist, acts, today, days=7)
    status = {r["date"]: r["status"] for r in adh["days"]}
    assert status == {"2026-12-03": "hit", "2026-12-04": "partial", "2026-12-05": "missed", "2026-12-06": "rest"}
    assert adh["rate"] == round(100 * 2.5 / 4)


def test_training_zones_from_garmin_thresholds_and_ride_power():
    today = date(2026, 12, 7)
    rides = [{"date": "2026-12-01", "sport": "bike", "duration_min": 60, "norm_power": 260}]
    z = metrics.training_zones({}, {"lthr_run": 170, "lt_speed_mps": 4.0}, rides, {}, {"max": 190, "rest": 48}, today)
    assert z["run"]["lthr"] == 170 and z["run"]["hr"][1] == {"zone": "Z2", "name": "Endurance", "lo": 144, "hi": 152}
    assert z["run"]["threshold_pace"] == "4:10"
    assert z["bike"]["ftp"] == 247 and z["bike"]["power"][1]["hi"] == round(0.75 * 247)
    assert metrics.training_zones({"lthr_run": 160}, {"lthr_run": 170}, [], {}, {"max": 190}, today)["run"]["lthr"] == 160


def test_extract_thresholds_handles_garmin_speed_units():
    out = extract_thresholds({"speed_and_heart_rate": {"speed": 0.40, "heartRate": 168}}, {"functionalThresholdPower": 255})
    assert out == {"lthr_run": 168, "lt_speed_mps": 4.0, "ftp_bike": 255}
    assert extract_thresholds(None, None) == {}


def test_season_plan_down_weeks_and_taper():
    today = date(2026, 12, 7)
    events = metrics.event_status([{"name": "Marathon", "date": "2027-04-12", "sport": "run", "distance": "marathon", "priority": "A"}], today)
    season = metrics.season_plan(events, 8, [], today)
    weeks = season["weeks"]
    assert sum(w["current"] for w in weeks) == 1
    downs = [w for w in weeks if w["down_week"]]
    assert downs and all(w["phase"] in ("base", "build") and w["target_h"] < 8 for w in downs)
    # the week before a new phase is a recovery week, and down weeks don't move as time passes
    later = metrics.season_plan(metrics.event_status([{"name": "Marathon", "date": "2027-04-12", "sport": "run", "distance": "marathon", "priority": "A"}], date(2026, 12, 21)), 8, [], date(2026, 12, 21))
    assert {w["week"] for w in later["weeks"] if w["down_week"]} <= {w["week"] for w in downs}
    race = next(w for w in weeks if w["phase"] == "race")
    assert race["target_h"] < min(w["target_h"] for w in weeks if w["phase"] == "taper")


def test_fuel_status_scores_last_week_as_form_factor():
    today = date(2026, 12, 8)
    d = lambda i: (today - __import__("datetime").timedelta(days=i)).isoformat()
    assert metrics.fuel_status({d(0): {"food": "right"}}, today) is None  # too few days logged
    good = metrics.fuel_status({d(i): {"food": "right", "drink": "right"} for i in range(5)}, today)
    assert good["effect"] == "supports" and good["score_pct"] == 100
    bad = metrics.fuel_status({d(i): {"food": "too_little", "drink": "right"} for i in range(4)}, today)
    assert bad["effect"] == "limits" and bad["under_fuelled_days"] == 4 and "too little" in bad["note"]


def test_script_run_never_replaces_todays_ai_advice():
    from coach.pipeline import keep_ai_coach
    today = date(2026, 12, 8)
    ai_coach = {"source": "gemini-3.8-flash"}
    store = {"coach": ai_coach, "coach_history": {"2026-12-08": ai_coach}}
    assert keep_ai_coach(store, {"source": "fallback"}, today)
    assert not keep_ai_coach(store, {"source": "gemini-3.6-flash"}, today)
    assert not keep_ai_coach(store, {"source": "fallback"}, date(2026, 12, 9))  # new day: script advice is fine


def test_last_session_flags_easy_run_done_too_hard_and_fallback_gives_feedback():
    from coach import ai
    today = date(2026, 12, 10)
    hist = {"2026-12-09": {"today": {"date": "2026-12-09", "sport": "run", "title": "Easy run", "duration_min": 50, "intensity": "easy"}}}
    acts = [{"date": "2026-12-09", "start": "2026-12-09 18:00:00", "sport": "run", "name": "Evening run",
             "duration_min": 52, "distance_km": 10.1, "avg_hr": 158, "aerobic_te": 4.2}]
    zones = metrics.training_zones({}, {"lthr_run": 170}, acts, {}, {"max": 190, "rest": 48}, today)
    ls = metrics.last_session(acts, metrics.plan_adherence(hist, acts, today), zones, today)
    assert ls["plan_status"] == "hit" and ls["hr_zone"] == "Z3" and ls["rating"] == "too_hard" and not ls["is_today"]
    fb = ai._fallback_feedback(ls, today)
    assert fb["about"].startswith("Yesterday's 10.1 km run") and "zone 2" in fb["to_improve"] and fb["rating"] == "too_hard"
    assert ls["execution_score"] <= 5 and "done in full" in fb["well_done"]
    # well-executed threshold session: full duration, threshold reached -> high score, praise
    hist["2026-12-09"]["today"].update(title="Threshold run", intensity="threshold")
    acts[0].update(avg_hr=150, max_hr=172, aerobic_te=3.6)
    ls = metrics.last_session(acts, metrics.plan_adherence(hist, acts, today), zones, today)
    assert ls["execution_score"] == 10 and ls["rating"] == "strong" and not ls["improve"]
    assert any("target intensity" in g for g in ls["good"])
    assert metrics.last_session(acts, None, zones, date(2026, 12, 20)) is None


def test_adherence_keeps_plan_made_before_todays_session():
    today = date(2026, 12, 10)
    hist = {"2026-12-10": {"planned_today": {"sport": "run", "title": "Long run", "duration_min": 120},
                           "today": {"sport": "run", "title": "Done: run", "duration_min": 40}}}
    acts = [{"date": "2026-12-10", "sport": "run", "duration_min": 40}]
    assert metrics.plan_adherence(hist, acts, today)["days"][-1]["status"] == "partial"

def test_technique_compares_with_similar_pace_runs_and_flags_imbalance():
    from coach import ai
    hist = [{"id": f"r{i}", "date": f"2026-11-{10 + i}", "sport": "run", "pace": 5.0, "cadence": 170, "gct_ms": 250,
             "vert_ratio": 8.0, "stride_cm": 115} for i in range(5)]
    hist.append({"id": "fast", "date": "2026-11-20", "sport": "run", "pace": 3.9, "cadence": 190, "gct_ms": 200})
    act = {"id": "now", "date": "2026-12-09", "sport": "run", "pace": 5.1, "cadence": 176, "gct_ms": 262,
           "vert_ratio": 8.0, "gct_balance": 52.0}
    t = metrics.technique(act, hist + [act])
    assert t["basis"] == "runs at similar pace" and t["compared_with"] == 5
    assert any(g.startswith("Cadence 176") for g in t["good"])
    assert any("Ground contact time 262" in w for w in t["watch"]) and any("balance" in w for w in t["watch"])
    assert not any("Vertical ratio" in x for x in t["good"] + t["watch"])  # unchanged -> not mentioned
    ls = {"activity": {"date": "2026-12-09", "sport": "run", "distance_km": 10}, "rating": "unplanned",
          "good": ["ok"], "improve": [], "technique": t}
    fb = ai._fallback_feedback(ls, date(2026, 12, 10))
    assert "Cadence 176" in fb["technique_good"] and "Ground contact" in fb["technique_watch"]
    assert metrics.technique({"date": "2026-12-09", "sport": "strength"}, hist) is None

def test_combined_run_and_strength_become_two_garmin_workouts_with_main_set_targets():
    from coach import garmin_workout as gw, pipeline
    w = {"date": "2026-12-11", "sport": "run", "title": "Easy run + strength", "duration_min": 70, "intensity": "easy",
         "structure": "10 min warm-up at 120-130 bpm, 40 min easy in endurance zone 2 (138-146 bpm), 5 min cool-down. "
                      "Then 20 min strength: 3x10 squats, 3x10 lunges, 3x30 s plank.", "purpose": "Base + robustness"}
    main, second = gw.sessions(w)
    assert (main["sport"], main["title"], main["duration_min"]) == ("run", "Easy run", 50) and "squats" not in main["structure"]
    assert (second["sport"], second["duration_min"], second["date"]) == ("strength", 20, "2026-12-11") and "squats" in second["structure"]
    steps = gw.build_workout(main)["workoutSegments"][0]["workoutSteps"]
    assert [s["stepType"]["stepTypeKey"] for s in steps] == ["warmup", "interval", "cooldown"]
    assert (steps[0]["targetValueOne"], steps[1]["targetValueOne"], steps[1]["targetValueTwo"]) == (120, 138, 146)
    assert gw.build_workout(second)["sportType"]["sportTypeKey"] == "strength_training"
    assert gw.split_combined({**w, "title": "Easy run", "structure": "Keep the score easy"})["title"] == "Easy run"

    calls = []

    class Fake:
        def upload_workout(self, payload):
            calls.append(("upload", payload["sportType"]["sportTypeKey"], payload["estimatedDurationInSecs"]))
            return {"workoutId": 100 + len(calls)}

        def schedule_workout(self, wid, day):
            calls.append(("schedule", wid, day))

        def delete_workout(self, wid):
            calls.append(("delete", wid))

    store = {}
    e = pipeline.send_to_garmin(store, date(2026, 12, 11), {"id": "a", "key": "k", "workout": w}, client_factory=Fake)
    assert e["error"] is None and len(e["workout_ids"]) == 2
    assert [c[1:] for c in calls if c[0] == "upload"] == [("running", 3000), ("strength_training", 1200)]
    pipeline.send_to_garmin(store, date(2026, 12, 11), {"id": "b", "key": "k", "workout": w}, client_factory=Fake)
    assert {("delete", i) for i in e["workout_ids"]} <= set(calls)


def test_strength_duration_includes_set_rests_and_two_sessions_count_for_adherence():
    from coach import garmin
    act = garmin.extract_activity({"activityId": 1, "activityType": {"typeKey": "strength_training"},
                                   "startTimeLocal": "2026-12-10 18:00:00", "duration": 37 * 60, "movingDuration": 18 * 60})
    assert act["duration_min"] == 37
    today = date(2026, 12, 10)
    plan = {"date": "2026-12-10", "sport": "run", "title": "Easy run", "duration_min": 45, "intensity": "easy",
            "second": {"sport": "strength", "title": "Strength", "duration_min": 40, "intensity": "moderate", "structure": ""}}
    hist = {"2026-12-10": {"today": plan}}
    run = {"date": "2026-12-10", "start": "2026-12-10 07:00:00", "sport": "run", "duration_min": 46}
    adh = metrics.plan_adherence(hist, [run], today)
    assert adh["days"][-1]["status"] == "partial"  # strength still open
    ls = metrics.last_session([run], adh, {}, today)
    assert ls["plan_status"] == "hit" and ls["planned"]["title"] == "Easy run"
    acts = [run, {**act, "date": "2026-12-10"}]
    adh = metrics.plan_adherence(hist, acts, today)
    assert adh["days"][-1]["status"] == "hit"
    ls = metrics.last_session(acts, adh, {}, today)
    assert ls["planned"]["sport"] == "strength" and any("37 of 40" in g for g in ls["good"])

def test_garmin_targets_follow_the_metric_chosen_per_zone():
    from coach.garmin_workout import build_workout
    zones = {"bike": {"ftp": 250}, "run": {"lthr": 170, "threshold_pace": "4:00"}}
    flat = lambda w: [s for st in w["workoutSegments"][0]["workoutSteps"] for s in (st.get("workoutSteps") or [st])]
    kinds = lambda w: [(s["stepType"]["stepTypeKey"], s["targetType"]["workoutTargetTypeKey"]) for s in flat(w)]
    bike = build_workout({"sport": "bike", "intensity": "threshold", "duration_min": 75, "title": "FTP",
                          "structure": "15 min warm-up at 120-135 bpm, 3x10 min at 235-250 W, 5 min easy spin, 10 min cool-down"}, None, zones)
    assert all(k == "power.zone" for _, k in kinds(bike))
    steps = flat(bike)
    assert (steps[0]["targetValueOne"], steps[0]["targetValueTwo"]) == (125, 175) and steps[1]["targetValueOne"] == 235
    easy = flat(build_workout({"sport": "bike", "intensity": "easy", "duration_min": 60, "title": "Spin", "structure": "Easy spin"}, None, zones))
    assert (easy[0]["targetType"]["workoutTargetTypeKey"], easy[0]["targetValueOne"], easy[0]["targetValueTwo"]) == ("power.zone", 140, 188)
    thr = build_workout({"sport": "run", "intensity": "threshold", "duration_min": 60, "title": "Threshold",
                         "structure": "15 min warm-up, 4x8 min at 165-170 bpm, 2 min jog, 10 min cool-down"}, None, zones)
    assert {k for _, k in kinds(thr)} == {"pace.zone"}  # default run: pace in Z1-Z4
    iv = flat(thr)[1]
    assert round(1000 / iv["targetValueTwo"]) == 238 and round(1000 / iv["targetValueOne"]) == 254  # 3:58-4:14/km
    mp_w = {"sport": "run", "intensity": "race-pace", "duration_min": 70, "title": "MP",
            "structure": "15 min warm-up, 40 min at 4:30/km, 10 min cool-down"}
    assert round(1000 / flat(build_workout(mp_w, None, zones))[1]["targetValueOne"]) == 275  # written pace 4:25-4:35
    vo2 = flat(build_workout({"sport": "run", "intensity": "vo2max", "duration_min": 50, "title": "VO2",
                              "structure": "15 min warm-up, 5x3 min at 3:40/km, 2 min jog, 10 min cool-down"}, None, zones))
    assert (vo2[1]["targetType"]["workoutTargetTypeKey"], vo2[1]["targetValueOne"], vo2[1]["targetValueTwo"]) == ("heart.rate.zone", 170, 176)
    all_hr = {"run": {z: "hr" for z in ("Z1", "Z2", "Z3", "Z4", "Z5")}, "bike": {"Z2": "hr"}}
    thr = build_workout({"sport": "run", "intensity": "threshold", "duration_min": 60, "title": "Threshold",
                         "structure": "15 min warm-up, 4x8 min at 165-170 bpm, 2 min jog, 10 min cool-down"}, None, zones, all_hr)
    assert {k for _, k in kinds(thr)} == {"heart.rate.zone"} and flat(thr)[1]["targetValueOne"] == 165
    mp = flat(build_workout(mp_w, None, zones, all_hr))
    assert mp[1]["targetType"]["workoutTargetTypeKey"] == "heart.rate.zone" and (mp[1]["targetValueOne"], mp[1]["targetValueTwo"]) == (153, 161)
    no_pace = flat(build_workout(mp_w, None, {"run": {"lthr": 170}}))
    assert no_pace[0]["targetType"]["workoutTargetTypeKey"] == "heart.rate.zone"  # pace unknown -> heart rate
    ride = flat(build_workout({"sport": "bike", "intensity": "easy", "duration_min": 60, "title": "Spin", "structure": "Easy spin"}, None, zones, all_hr))
    assert ride[0]["targetType"]["workoutTargetTypeKey"] == "heart.rate.zone"  # bike Z2 chosen as heart rate


def test_progressive_main_set_becomes_one_garmin_step_per_part():
    from coach.garmin_workout import build_workout
    w = {"sport": "run", "intensity": "threshold", "duration_min": 65, "title": "Aerobic Base to Threshold Progression",
         "structure": "Warm-up: 15 min easy jog in recovery zone 1 (heart rate (HR) below 154 bpm). Main set: 25 min in "
                      "endurance zone 2 (heart rate (HR) 155-163 bpm, pace 4:53-5:32 min/km), progressing directly into 15 min "
                      "continuous at threshold zone 4 pace (4:15-4:33 min/km; target heart rate (HR) 173-181 bpm, strictly below "
                      "lactate threshold heart rate (LTHR) of 182 bpm). Cool-down: 10 min easy jog in recovery zone 1."}
    zones = {"run": {"lthr": 182, "threshold_pace": "4:20"}}
    steps = build_workout(w, None, zones)["workoutSegments"][0]["workoutSteps"]
    assert [(s["stepType"]["stepTypeKey"], s["endConditionValue"] // 60) for s in steps] == \
        [("warmup", 15), ("interval", 25), ("interval", 15), ("cooldown", 10)]
    pace = lambda s: (round(1000 / s["targetValueOne"]), round(1000 / s["targetValueTwo"]))  # noqa: E731 - s/km
    assert pace(steps[1]) == (332, 293) and pace(steps[2]) == (273, 255)  # 5:32-4:53 and 4:33-4:14 /km
    hr = build_workout(w, None, zones, {"run": {"Z2": "hr", "Z4": "hr"}})["workoutSegments"][0]["workoutSteps"]
    assert [(s["targetValueOne"], s["targetValueTwo"]) for s in hr[1:3]] == [(155, 163), (173, 181)]

def test_indoor_bike_steps_get_cadence_targets_outdoor_only_when_written():
    from coach.garmin_workout import build_workout
    flat = lambda w: [s for st in w["workoutSegments"][0]["workoutSteps"] for s in (st.get("workoutSteps") or [st])]
    rpm = lambda w: [(s["stepType"]["stepTypeKey"], s.get("secondaryTargetValueOne"), s.get("secondaryTargetValueTwo")) for s in flat(w)]
    zones = {"bike": {"ftp": 250}}
    vo2 = build_workout({"sport": "bike", "intensity": "vo2max", "duration_min": 60, "title": "Indoor VO2max",
                         "structure": "15 min warm-up, 5x4 min at 280-300 W, 3 min easy spin, 10 min cool-down"}, None, zones)
    assert rpm(vo2) == [("warmup", 85, 95), ("interval", 95, 105), ("recovery", 85, 95), ("cooldown", 85, 95)]
    assert flat(vo2)[1]["secondaryTargetType"]["workoutTargetTypeKey"] == "cadence"
    torque = build_workout({"sport": "bike", "intensity": "tempo", "duration_min": 60, "title": "Zwift torque",
                            "structure": "10 min warm-up at 95-100 rpm, 4x8 min low cadence 200-220 W, 4 min easy, 10 min cool-down"}, None, zones)
    assert rpm(torque)[:2] == [("warmup", 95, 100), ("interval", 60, 70)]
    outdoor = build_workout({"sport": "bike", "intensity": "easy", "duration_min": 90, "title": "Endurance ride",
                             "structure": "90 min steady at 160-180 W"}, None, zones)
    assert rpm(outdoor) == [("interval", None, None)]


def test_settings_are_sanitised_and_override_the_yaml_config():
    from coach import settings
    raw = {"athlete": {"max_hr": "188", "ftp_bike": 9999, "css_swim": "1:45", "sex": "x", "evil": 1},
           "availability": {"weekly_hours": "8,5", "rest_days": ["mon", "Friday", "nonsense"], "long_run_days": "Sun",
                            "gym_access": 1, "swim_days": ["Wednesday", "Monday"]},
           "goals": "Sub 3:10", "events": [{"name": "VCM", "date": "2027-04-18", "goal_time": "3:10:00", "sport": "run", "priority": "A"},
                                           {"name": "bad date", "date": "2027-13-01"}, {"date": "2027-05-01"}],
           "coach": {"plan_days": 99, "language": "Deutsch"}}
    s = settings.sanitize(raw)
    assert s["athlete"] == {"max_hr": 188, "ftp_bike": None, "css_swim": "1:45", "sex": None}
    av = s["availability"]
    assert av["weekly_hours"] == 8.5 and av["rest_days"] == ["Monday", "Friday"] and av["long_run_days"] == ["Sunday"]
    assert av["swim_days"] == ["Monday", "Wednesday"] and av["gym_access"] is True
    assert [e["name"] for e in s["events"]] == ["VCM"] and s["coach"] == {"language": "Deutsch"}
    yaml_cfg = {"athlete": {"name": "Me", "max_hr": 180, "lthr_run": 170}, "events": [{"name": "Old", "date": "2026-01-01"}],
                "availability": {"weekly_hours": 9, "rest_day": "Monday", "long_run_day": "Saturday", "long_ride_day": "Saturday"},
                "coach": {"language": "English", "plan_days": 7}}
    cfg = settings.effective_config(yaml_cfg, s)
    assert cfg["athlete"]["max_hr"] == 188 and cfg["athlete"]["lthr_run"] == 170 and cfg["athlete"]["name"] == "Me"
    assert cfg["availability"]["long_run_days"] == ["Sunday"] and cfg["availability"]["long_ride_days"] == ["Saturday"]
    assert cfg["events"][0]["name"] == "VCM" and cfg["goals"] == "Sub 3:10" and cfg["coach"]["plan_days"] == 7
    assert settings.effective_config(yaml_cfg, None)["availability"]["rest_days"] == ["Monday"]  # legacy single day


def test_script_advice_respects_scheduled_rest_day():
    from coach import ai
    summary = {"readiness_heuristic": 80, "recovery": {"flags": []}, "hr": {"rest": 50, "max": 190},
               "availability": {"rest_days": ["Friday"]}}
    advice = ai.fallback_coach(summary, date(2026, 12, 11), "disabled")  # a Friday
    assert advice["today"]["sport"] == "rest" and "rest day" in advice["today_focus"]["title"].lower()
    assert ai.fallback_coach(summary, date(2026, 12, 10), "disabled")["today"]["sport"] == "run"


def test_bike_indoor_setting_adds_cadence_and_data_values_ignore_typed_numbers():
    from coach import garmin_workout, settings

    class Client:
        def __init__(self): self.payloads = []
        def upload_workout(self, p): self.payloads.append(p); return {"workoutId": len(self.payloads)}
        def schedule_workout(self, *a): return {}
        def delete_workout(self, *a): pass

    ride = {"sport": "bike", "title": "Endurance ride", "intensity": "easy", "duration_min": 60, "structure": "60 min steady", "date": "2026-12-14"}
    c = Client()
    garmin_workout.push(c, ride, None, date(2026, 12, 14), zones={"bike": {"ftp": 250}}, indoor=True)
    step = c.payloads[0]["workoutSegments"][0]["workoutSteps"][0]
    assert (step["secondaryTargetValueOne"], step["secondaryTargetValueTwo"]) == (85, 95)
    assert settings.effective_config({"availability": {"indoor_trainer": True}}, None)["availability"]["bike_indoor"] is False
    store = {"activities": {"1": {"start": "2026-12-01", "date": "2026-12-01", "sport": "run", "max_hr": 193}},
             "thresholds": {"lthr_run": 171, "ftp_bike": 262}}
    v = metrics.values_from_data(store, {"max_hr": 200, "lthr_run": 180, "ftp_bike": 300}, date(2026, 12, 14))
    assert (v["max_hr"]["value"], v["lthr_run"]["value"], v["ftp_bike"]["value"]) == (193, 171, 262)
    assert v["ftp_bike"]["source"] == "Garmin FTP" and v["resting_hr"]["source"] == "default value"



def test_self_service_account_lifecycle_never_needs_user_secrets(tmp_path, monkeypatch):
    import json
    import os
    import shutil
    from pathlib import Path

    import garminconnect

    from coach import accounts, pipeline

    monkeypatch.setattr(crypto.encrypt_json, "__defaults__", (1000,))  # fast PBKDF2 in tests
    cfg, data, site = tmp_path / "cfg", tmp_path / "data", tmp_path / "site"
    cfg.mkdir()
    (cfg / "max.yaml").write_text("primary: true\nathlete: {name: Max}\n", encoding="utf-8")
    shutil.copy(Path(pipeline.ROOT) / "config" / "users" / "_template.yaml", cfg / "_template.yaml")
    monkeypatch.setattr(pipeline, "CONFIG_DIR", cfg)
    monkeypatch.setattr(pipeline, "DATA_DIR", data)
    pem = crypto.new_private_key_pem()
    pub = crypto.public_key_b64(pem)
    for k, v in {"SESSION_PRIVATE_KEY": pem, "DASHBOARD_PASSWORD": "pw-max", "DISPATCH_TOKEN": "tok",
                 "GITHUB_REPOSITORY": "o/r", "GEMINI_API_KEY": "admin-key"}.items():
        monkeypatch.setenv(k, v)
    run = lambda user, **sess: pipeline.main(["--no-sync", "--no-ai", "--today", "2026-12-06", "--user", user,  # noqa: E731
                                              "--site", str(site), "--session-enc", json.dumps(crypto.seal_json({"user": user, **sess}, pub))])

    # Only the admin (whose typed password matches the secret) can create accounts.
    assert run("max", password="wrong", action="admin_create", id="anna", new_password="initial-pw1") == 2
    assert run("max", password="pw-max", action="admin_create", id="anna", name="Anna", new_password="initial-pw1") == 0
    assert yaml_load(cfg / "anna.yaml")["locked"] is True and yaml_load(cfg / "anna.yaml")["events"] == []
    store = crypto.load_encrypted(site / "u" / "anna" / "store.enc", "initial-pw1")
    assert store["account"]["must_change"] is True
    assert crypto.load_encrypted(site / "u" / "anna" / "dispatch.enc", "initial-pw1") == {"token": "tok", "repo": "o/r"}
    assert json.loads((site / "session-key.json").read_text())["spki"] == pub
    assert [a["id"] for a in crypto.load_encrypted(data / "max" / "store.enc", "pw-max")["accounts"]] == ["anna", "max"]

    # The daily run skips the locked account but still publishes its encrypted files.
    assert pipeline.main(["--no-sync", "--no-ai", "--today", "2026-12-06", "--user", "anna", "--site", str(site)]) == 2
    assert run("anna", password="initial-pw1", action="ai_key", gemini_key="AIzaSyA-user-key-1234567890") == 0
    assert crypto.load_encrypted(data / "anna" / "keys.enc", "initial-pw1") == {"gemini": "AIzaSyA-user-key-1234567890"}
    with accounts.ai_env(True, data / "anna", "initial-pw1"):
        assert os.environ["GEMINI_API_KEY"] == "AIzaSyA-user-key-1234567890" and os.environ["COACH_PROVIDER"] == "gemini"
    assert os.environ["GEMINI_API_KEY"] == "admin-key" and "COACH_PROVIDER" not in os.environ
    with accounts.ai_env(True, data / "nobody", "x"):
        assert "GEMINI_API_KEY" not in os.environ  # never the admin's key

    # Garmin sign-in with MFA across two runs; the Garmin password is never written anywhere.
    class FakeGarmin:
        def __init__(self, *a, **kw):
            self.client = type("C", (), {"dumps": lambda _: '{"oauth": "tokens"}'})()

        def login(self):
            return "needs_mfa", {"cookies": "c"}

        def resume_login(self, state, code):
            assert state == {"cookies": "c"} and code == "123456"

        def get_full_name(self):
            return "Anna A."

    monkeypatch.setattr(garminconnect, "Garmin", FakeGarmin)
    assert run("anna", password="initial-pw1", action="garmin", garmin_email="a@x.at", garmin_password="g-secret") == 0
    store = crypto.load_encrypted(data / "anna" / "store.enc", "initial-pw1")
    assert store["account"]["garmin"]["status"] == "needs_mfa" and (data / "anna" / "garmin_mfa.enc").exists()
    assert run("anna", password="initial-pw1", action="garmin_mfa", mfa_code="123 456") == 0
    store = crypto.load_encrypted(data / "anna" / "store.enc", "initial-pw1")
    assert store["account"]["garmin"]["status"] == "ok" and store["account"]["garmin"]["name"] == "Anna A."
    assert "summary" in store and store["config"]["user"] == "anna"  # a full (empty-data) coach run followed
    assert not (data / "anna" / "garmin_mfa.enc").exists()
    assert not any(b"g-secret" in f.read_bytes() or b"a@x.at" in f.read_bytes() for f in tmp_path.rglob("*") if f.is_file())

    # Password change re-encrypts everything; the old password stops working.
    assert run("anna", password="initial-pw1", action="password", new_password="short") == 0
    assert crypto.load_encrypted(data / "anna" / "store.enc", "initial-pw1")["account"]["last"]["ok"] is False
    assert run("anna", password="initial-pw1", action="password", new_password="new-secret-9") == 0
    for name in ("store.enc", "garmin_tokens.enc", "keys.enc", "dispatch.enc"):
        crypto.load_encrypted(data / "anna" / name, "new-secret-9")
        with pytest.raises(Exception):
            crypto.load_encrypted(data / "anna" / name, "initial-pw1")
    assert crypto.load_encrypted(site / "u" / "anna" / "store.enc", "new-secret-9")["account"]["must_change"] is False
    assert run("anna", password="new-secret-9") == 0  # plain sealed run (e.g. dashboard sync)
    assert run("max", password="pw-max", action="admin_delete", id="anna") == 0
    assert not (cfg / "anna.yaml").exists() and not (data / "anna").exists() and not (site / "u" / "anna").exists()
    assert run("max", password="pw-max", action="admin_delete", id="max") == 0  # refused, reported in the store
    assert "cannot" in crypto.load_encrypted(data / "max" / "store.enc", "pw-max")["account"]["last"]["message"]


def yaml_load(path):
    import yaml

    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_daily_run_time_schedules_sync_and_ai_also_for_self_service_accounts(tmp_path, monkeypatch):
    import json
    import shutil
    from datetime import datetime, timezone
    from pathlib import Path

    from coach import accounts, pipeline, schedule, settings

    monkeypatch.setattr(crypto.encrypt_json, "__defaults__", (1000,))
    cfg, data, site = tmp_path / "cfg", tmp_path / "data", tmp_path / "site"
    cfg.mkdir()
    (cfg / "max.yaml").write_text("primary: true\nathlete: {name: Max}\n", encoding="utf-8")
    shutil.copy(Path(pipeline.ROOT) / "config" / "users" / "_template.yaml", cfg / "_template.yaml")
    monkeypatch.setattr(pipeline, "CONFIG_DIR", cfg)
    monkeypatch.setattr(pipeline, "DATA_DIR", data)
    pem = crypto.new_private_key_pem()
    pub = crypto.public_key_b64(pem)
    for k, v in {"SESSION_PRIVATE_KEY": pem, "DASHBOARD_PASSWORD": "pw-max", "GITHUB_REPOSITORY": "o/r"}.items():
        monkeypatch.setenv(k, v)
    for k in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(k, raising=False)

    def run(user, pw, *extra, **sess):
        return pipeline.main(["--no-sync", "--no-ai", "--today", "2026-12-16", "--user", user, "--site", str(site), *extra,
                              "--session-enc", json.dumps(crypto.seal_json({"user": user, "password": pw, **sess}, pub))])

    def save_settings(user, pw, daily_run):
        return run(user, pw, "--settings-enc", json.dumps(crypto.encrypt_json({"coach": {"daily_run": daily_run}}, pw)))

    assert settings.sanitize({"coach": {"daily_run": "6:00"}})["coach"]["daily_run"] == "06:00"
    assert settings.sanitize({"coach": {"daily_run": "25:00"}})["coach"]["daily_run"] is None
    assert run("max", "pw-max", action="admin_create", id="anna", name="Anna", new_password="initial-pw1") == 0
    assert not accounts.autorun_file(data / "anna").exists()  # opt-in only
    assert save_settings("anna", "initial-pw1", "06:00") == 0 and save_settings("max", "pw-max", "07:00") == 0
    assert accounts.load_autorun(data / "anna") == "initial-pw1"
    assert not accounts.autorun_file(data / "max").exists()  # secret-based account needs no sealed password
    plan = schedule.load(pipeline.schedule_file())
    assert plan["anna"] == {"daily_run": "06:00", "timezone": "Europe/Vienna"} and plan["max"]["daily_run"] == "07:00"

    utc = lambda h, m=0, d=16: datetime(2026, 12, d, h, m, tzinfo=timezone.utc)  # noqa: E731 - Vienna = UTC+1
    f = pipeline.schedule_file()
    assert schedule.due(f, now=utc(4, 59)) == {} and schedule.due(f, now=utc(5, 30)) == {"anna": "2026-12-16"}
    assert set(schedule.due(f, now=utc(6, 10))) == {"anna", "max"} and schedule.due(f, now=utc(10, 30)) == {}
    schedule.update(f, "late", "23:00", None)
    assert schedule.due(f, now=utc(0, 30, 17)) == {"late": "2026-12-16"}  # after midnight, still yesterday's run
    schedule.update(f, "late", None, None)

    # The hourly check runs the due user (password unsealed, AI enabled) exactly once per day.
    real_due, now = schedule.due, utc(5, 30)
    monkeypatch.setattr(schedule, "due", lambda path, users=None, now_=None: real_due(path, users, now))
    assert pipeline.main(["--scheduled", "--no-sync", "--no-ai", "--today", "2026-12-16", "--site", str(site)]) == 0
    store = crypto.load_encrypted(data / "anna" / "store.enc", "initial-pw1")
    assert "No AI key" in str(store["coach"].get("ai_error"))  # this run attempted the AI (the settings run had it off)
    assert schedule.load(f)["anna"]["last_run"] == "2026-12-16" and "last_run" not in schedule.load(f)["max"]
    assert real_due(f, now=now) == {}

    # A password change re-seals it; "Off" deletes the sealed password and the schedule entry.
    assert run("anna", "initial-pw1", action="password", new_password="new-secret-9") == 0
    assert accounts.load_autorun(data / "anna") == "new-secret-9"
    assert save_settings("anna", "new-secret-9", None) == 0
    assert not accounts.autorun_file(data / "anna").exists() and "anna" not in schedule.load(f)



def test_strides_after_an_easy_run_stay_separate_fast_repeats():
    from coach.garmin_workout import build_workout
    w = {"sport": "run", "intensity": "easy", "duration_min": 50, "title": "Easy + strides",
         "structure": "Main set: 45 min easy zone 2 run, then 6 x 20 sec strides with 60 sec easy jog recovery."}
    steps = build_workout(w, None, {"run": {"threshold_pace": "4:25", "lthr": 182}},
                          {"run": {"Z5": "hr"}})["workoutSegments"][0]["workoutSteps"]
    assert [s.get("stepType", {}).get("stepTypeKey") for s in steps] == ["interval", "repeat"]
    assert steps[0]["endConditionValue"] == 2700
    work, rec = steps[1]["workoutSteps"]
    assert steps[1]["numberOfIterations"] == 6 and work["endConditionValue"] == 20 and rec["endConditionValue"] == 60
    # 20 s is too short for heart rate: pace even though Z5 is set to heart rate, faster than Z5 pace
    assert work["targetType"]["workoutTargetTypeKey"] == "pace.zone" and 1000 / work["targetValueTwo"] < 4 * 60


# ---------------------------------------------------------------- race predictor, projection, injury, swim, bricks, push

def _run(d, km, pace, hr, aid, hour=7):
    return {"id": aid, "date": d.isoformat(), "start": f"{d.isoformat()} {hour:02d}:00:00", "sport": "run",
            "distance_km": km, "duration_min": km * pace, "pace": pace, "avg_hr": hr}


def test_race_predictor_marathon_and_703_with_status():
    from datetime import timedelta
    from coach import insights
    today = date(2026, 12, 1)
    acts = [_run(today - timedelta(days=10), 10, 4.2, 168, 1), _run(today - timedelta(days=5), 30, 5.0, 140, 2)]
    acts += [_run(today - timedelta(days=d), 12, 5.2, 140, 10 + d) for d in range(1, 29, 2)]
    zones = {"run": {"threshold_pace": "4:15", "lthr": 180}, "bike": {"ftp": 260}}
    events = [{"name": "Marathon", "date": "2027-04-18", "days_out": 138, "sport": "run", "distance": "marathon", "goal_time": "3:10:00"},
              {"name": "70.3", "date": "2027-08-29", "days_out": 271, "sport": "tri", "distance": "70.3", "goal_time": "5:00:00"}]
    out = insights.race_predictor(events, acts, zones, {"marathon_s": 11500}, today,
                                  swim={"css_s": 100}, brick={"fade_pct": 6}, weight=75)
    m, t = out
    assert m["kind"] == "marathon" and len(m["sources"]) == 3
    assert 3 * 3600 < m["predicted_s"] < 3.5 * 3600
    assert m["status"] in ("ahead", "on_track", "behind") and m["goal_pace_per_km"] == "4:30"
    assert t["kind"] == "70.3" and [s["leg"] for s in t["splits"]][0].startswith("Swim")
    swim_s = metrics.parse_hms(t["splits"][0]["time"])
    assert swim_s == pytest.approx(19 * 105, abs=2)  # CSS 1:40 x 1.05 over 1.9 km
    store = {}
    insights.record_predictions(store, out, today)
    assert store["predictor_history"][today.isoformat()]["Marathon"] == m["predicted_s"]


def test_injury_risk_flags_mileage_jump_and_worn_shoes_with_stable_keys():
    from datetime import timedelta
    from coach import insights
    today = date(2026, 12, 6)
    acts = [_run(today - timedelta(days=d), 6, 5.5, 140, d) for d in range(8, 35, 3)]  # ~16 km per week before
    acts += [_run(today - timedelta(days=d), 10, 5.5, 140, 100 + d) for d in range(0, 5)]  # 50 km this week
    gear = [{"id": "a", "name": "Pegasus", "kind": "shoes", "km": 820, "max_km": None},
            {"id": "b", "name": "Bike", "kind": "bike", "km": 5000}]
    r = insights.injury_risk(acts, {"acwr": 1.6}, gear, today)
    keys = {w["key"] for w in r["warnings"]}
    assert "mileage-2026-W49-high" in keys and "acwr-2026-W49-high" in keys and "shoe-a-high" in keys
    assert r["level"] == "high" and [s["name"] for s in r["shoes"]] == ["Pegasus"]
    assert insights.injury_risk(acts[:9], None, [], today)["level"] == "low"


def test_css_test_beats_estimate_and_swim_tips():
    from datetime import timedelta
    from coach import insights
    today = date(2026, 12, 1)
    assert insights.css_from_test("7:20", "3:30") == 115
    swims = [{"id": i, "date": (today - timedelta(days=i * 5)).isoformat(), "sport": "swim", "distance_km": 2.0,
              "pace": 2.0, "swolf": 40, "stroke_rate": 22} for i in range(1, 8)]
    s = insights.swim_analysis(swims, {"css_test_400": "7:20", "css_test_200": "3:30", "css_test_date": "2026-11-20"}, today)
    assert s["css"] == "1:55" and "test" in s["css_source"] and not s["test_due"]
    assert any("Stroke rate" in t for t in s["tips"]) and s["paces"][2]["pace"] == "1:53–1:57"
    est = insights.swim_analysis(swims, {}, today)
    assert est["css_s"] == pytest.approx(120 * 0.97) and est["test_due"]
    assert insights.swim_analysis([], {}, today) is None


def test_bricks_detect_run_off_the_bike_and_its_fade():
    from datetime import timedelta
    from coach import insights
    today = date(2026, 12, 1)
    d = today - timedelta(days=3)
    bike = {"id": 1, "date": d.isoformat(), "start": f"{d.isoformat()} 08:00:00", "sport": "bike", "duration_min": 90, "distance_km": 45}
    brick_run = {**_run(d, 5, 5.5, 150, 2), "start": f"{d.isoformat()} 09:33:00"}
    later_run = {**_run(d, 5, 5.0, 150, 3), "start": f"{d.isoformat()} 18:00:00"}
    normal = [_run(today - timedelta(days=k), 10, 5.0, 150 + k % 3, 10 + k) for k in range(4, 12)]
    b = insights.bricks([bike, brick_run, later_run, *normal], today)
    assert b["count_total"] == 1 and b["recent"][0]["gap_min"] == 3
    assert b["fade_pct"] == pytest.approx(10.0) and any("slower" in t for t in b["tips"])
    assert insights.bricks(normal, today) is None


def test_race_projection_reaches_race_day_with_taper():
    from datetime import timedelta
    from coach import insights
    today = date(2026, 12, 1)
    series = [{"date": (today - timedelta(days=i)).isoformat(), "load": 80, "ctl": 70, "atl": 80, "tsb": -10} for i in range(28, -1, -1)]
    focus = {"name": "M", "date": (today + timedelta(days=60)).isoformat(), "days_out": 60, "sport": "run"}
    p = insights.race_projection(series, [], None, focus, today)
    assert p["race_day"]["date"] == focus["date"] and p["basis"] == "current load"
    assert p["race_day"]["tsb"] > 0 and p["state"] in ("on_target", "too_fresh", "too_tired")
    assert insights.race_projection(series, [], None, None, today) is None


def test_brick_becomes_bike_and_run_workouts_for_garmin():
    from coach.garmin_workout import sessions
    out = sessions({"date": "2026-09-20", "sport": "brick", "title": "Brick", "duration_min": 105, "intensity": "race-pace",
                    "structure": "15 min warm-up, 60 min zone 3 (190-210 W), then 20 min run at 4:40-4:50 min/km, 5 min walk."})
    assert [(s["sport"], s["duration_min"]) for s in out] == [("bike", 85), ("run", 20)]
    assert "W" in out[0]["structure"] and out[1]["structure"].startswith("20 min run")


def test_schedule_push_pending_survives_daily_run_changes_and_respects_window(tmp_path):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from coach import schedule
    f = tmp_path / "schedule.json"
    schedule.update(f, "anna", "06:00", "Europe/Vienna")
    schedule.set_push_pending(f, "anna", True)
    schedule.update(f, "anna", None, "Europe/Vienna")
    assert schedule.load(f)["anna"].get("push_pending") and "daily_run" not in schedule.load(f)["anna"]
    night = datetime(2026, 12, 1, 3, 0, tzinfo=ZoneInfo("UTC"))  # 04:00 Vienna
    morning = datetime(2026, 12, 1, 7, 0, tzinfo=ZoneInfo("UTC"))  # 08:00 Vienna
    assert schedule.push_due(f, night) == [] and schedule.push_due(f, morning) == ["anna"]
    schedule.set_push_pending(f, "anna", False)
    assert "anna" not in schedule.load(f)


def test_push_messages_are_sent_once_and_predictor_flips_only():
    from coach import notify
    today = date(2026, 12, 7)  # Monday
    store = {}
    summary = {"injury": {"warnings": [{"key": "acwr-2026-W50-warn", "level": "warn", "title": "Load spike", "detail": "d", "advice": "a"}]},
               "predictor": [{"event": "M", "status": "on_track", "diff_s": 30, "predicted": "3:10:30", "goal": "3:10:00"}],
               "season": {"weeks": [{"week": "2026-11-30", "target_h": 8, "phase": "base"}, {"week": "2026-12-07", "target_h": 9, "phase": "build"}]},
               "weekly_volume": [{"week": "2026-11-30", "total_hours": 7.5}], "adherence": {"weeks": [{"week": "2026-11-30", "rate": 80}]}}
    coach = {"today": {"sport": "run", "title": "Tempo run", "duration_min": 65, "intensity": "tempo", "date": today.isoformat()},
             "today_focus": {"title": "Sleep 8 h"}}
    first = notify.compose(store, summary, coach, today, focus=True, weekly=True)
    assert {m["kind"] for m in first} == {"injury", "weekly", "focus"}  # first predictor status is stored silently
    focus = next(m for m in first if m["kind"] == "focus")
    assert focus["title"] == "🏃 Today: Tempo run" and "1:05 h" in focus["body"] and "Sleep 8 h" in focus["body"]
    assert "7.5 h of 8 h" in next(m for m in first if m["kind"] == "weekly")["body"]
    summary["predictor"][0].update(status="behind", diff_s=400)
    again = notify.compose(store, summary, coach, today, focus=True, weekly=True)
    assert [m["kind"] for m in again] == ["predictor"]


def test_extract_gear_reads_shoes_and_fetches_missing_distance():
    from coach.garmin import extract_gear
    items = [{"uuid": "ab-cd", "displayName": "Pegasus 40", "gearTypeName": "Shoes", "maximumMeters": 800000, "gearStatusName": "active"},
             {"uuid": "ef", "customMakeModel": "Canyon", "gearTypeName": "Bike"}]
    g = extract_gear(items, lambda uid: {"totalDistance": 412000.0} if uid == "ab-cd" else None)
    shoe = next(x for x in g if x["kind"] == "shoes")
    assert shoe["name"] == "Pegasus 40" and shoe["km"] == 412 and shoe["max_km"] == 800 and not shoe.get("retired")


def test_vapid_subject_is_accepted_by_py_vapid(monkeypatch):
    from py_vapid import _check_sub
    from coach import notify
    monkeypatch.setenv("GITHUB_REPOSITORY", "Me/endurance-coach")
    assert _check_sub(notify._subject())


def test_ready_push_after_triggered_run(tmp_path, monkeypatch):
    from coach import notify, pipeline
    (tmp_path / "anna-1").mkdir()
    sent = []
    monkeypatch.setattr(notify, "send_all", lambda d, msgs: sent.append((d.name, msgs[0]["title"])) or {"sent": 1})
    assert notify.send_ready(tmp_path, "anna-1:chat") == {"sent": 1}
    assert sent == [("anna-1", "💬 The coach answered")]
    assert notify.send_ready(tmp_path, "anna-1:bogus") is None
    assert notify.send_ready(tmp_path, "../x:chat") is None and len(sent) == 1

    out = tmp_path / "out.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    user = pipeline.User("anna-1", {}, False)
    user.outcome = "coach"
    monkeypatch.setattr(notify, "devices", lambda d: 0)
    pipeline.report_ready(user)
    assert not out.exists()  # no phone subscribed: the deploy job skips the push
    monkeypatch.setattr(notify, "devices", lambda d: 1)
    pipeline.report_ready(user)
    assert out.read_text() == "ready=anna-1:coach\n"


def test_race_day_verdict_is_shared_and_levers_explain_the_gap():
    from datetime import timedelta
    from coach import insights
    assert insights.expected_gain_pct(7) == 0 and insights.expected_gain_pct(400) == insights.GAIN_MAX
    today = date(2026, 12, 1)
    acts = [_run(today - timedelta(days=d), 10, 5.0, 150, d) for d in range(1, 29, 3)]  # short runs, low volume
    zones = {"run": {"threshold_pace": "4:30", "lthr": 180}}
    ev = {"name": "Vienna", "date": "2027-04-18", "days_out": 138, "sport": "run", "distance": "marathon", "goal_time": "3:10:00"}
    (p,) = insights.race_predictor([ev], acts, zones, {}, today, adherence=60)
    assert p["race_day_s"] < p["predicted_s"] and p["gain_pct"] > 0
    assert p["status"] == insights._status(p["race_diff_pct"])  # verdict from race day, not today
    areas = [l["area"] for l in p["levers"]]
    assert areas[0] == "Consistency" and {"Threshold pace", "Long run", "Running volume"} <= set(areas)
    coach = {"race_outlook": [{"event": "vienna", "on_track": "too early to tell", "projected": "2:59"}]}
    insights.align_outlook(coach, [p])
    o = coach["race_outlook"][0]
    assert o["on_track"] == insights.OUTLOOK_STATUS[p["status"]] and o["projected"] == p["race_day_range"]
    empty = {"race_outlook": []}
    insights.align_outlook(empty, [p])
    assert empty["race_outlook"][0]["key_focus"] == p["levers"][0]["step"]


def test_perfect_training_curve_ends_at_race_day_and_beats_typical():
    from datetime import timedelta
    from coach import insights
    today = date(2026, 12, 1)
    acts = [_run(today - timedelta(days=d), 10, 5.0, 150, d) for d in range(1, 29, 3)]
    ev = {"name": "M", "date": "2027-04-18", "days_out": 138, "sport": "run", "distance": "marathon", "goal_time": "2:50:00"}
    (p,) = insights.race_predictor([ev], acts, {"run": {"threshold_pace": "4:30"}}, {}, today)
    c = p["curve"]
    assert c[0]["date"] == today.isoformat() and c[-1]["date"] == ev["date"]
    assert c[-1]["typical_s"] == p["race_day_s"] and c[-1]["perfect_s"] == p["best_s"] < p["race_day_s"]
    assert all(a["typical_s"] >= b["typical_s"] for a, b in zip(c, c[1:]))  # only gets faster
    assert p["best_s"] >= p["predicted_s"] * (1 - insights.PERFECT["max"] / 100) - 1
    assert "out of reach" in p["levers"][-1]["step"]  # 2:50 is beyond even perfect training
