"""Pull data from Garmin Connect and reduce it to compact daily/activity records."""

from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

from .metrics import classify_sport

log = logging.getLogger(__name__)

PREDICTION_HISTORY_DAYS = 120


def dig(obj: Any, *path: Any, default: Any = None) -> Any:
    """Safely walk nested dicts/lists."""
    for key in path:
        if obj is None:
            return default
        if isinstance(obj, dict):
            obj = obj.get(key)
        elif isinstance(obj, list) and isinstance(key, int):
            obj = obj[key] if -len(obj) <= key < len(obj) else None
        else:
            return default
    return default if obj is None else obj


def _round(value: Any, ndigits: int = 1) -> float | None:
    try:
        return None if value is None else round(float(value), ndigits)
    except (TypeError, ValueError):
        return None


def _primary_device_entry(mapping: Any) -> dict[str, Any] | None:
    """Garmin keys some metrics by device id; prefer the primary training device."""
    if not isinstance(mapping, dict) or not mapping:
        return None
    entries = [v for v in mapping.values() if isinstance(v, dict)]
    for entry in entries:
        if entry.get("primaryTrainingDevice"):
            return entry
    return entries[0] if entries else None


def _drop_none(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if v is not None}


def _local_hhmm(ms: Any) -> str | None:
    """Garmin '...TimestampLocal' values are epoch-ms shifted to local wall time."""
    if not isinstance(ms, (int, float)):
        return None
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%H:%M")


def _parse_ts(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value)[:19])
    except (TypeError, ValueError):
        return None


def stress_by_hour(stress: Any) -> list[int | None] | None:
    """Average stress (0-100) per local hour of day from Garmin's ~3-minute samples."""
    samples = dig(stress, "stressValuesArray")
    if not isinstance(samples, list) or not samples:
        return None
    gmt, local = _parse_ts(dig(stress, "startTimestampGMT")), _parse_ts(dig(stress, "startTimestampLocal"))
    offset_ms = (local - gmt).total_seconds() * 1000 if gmt and local else 0
    buckets: list[list[int]] = [[] for _ in range(24)]
    for sample in samples:
        if not (isinstance(sample, list) and len(sample) >= 2 and isinstance(sample[0], (int, float))):
            continue
        value = sample[1]
        if isinstance(value, (int, float)) and value >= 0:  # negative = activity / no data
            hour = datetime.fromtimestamp((sample[0] + offset_ms) / 1000, tz=timezone.utc).hour
            buckets[hour].append(value)
    hourly = [round(sum(b) / len(b)) if b else None for b in buckets]
    return hourly if any(v is not None for v in hourly) else None


# ---------------------------------------------------------------- extraction


def extract_daily(
    stats: Any = None,
    sleep: Any = None,
    hrv: Any = None,
    readiness: Any = None,
    training_status: Any = None,
    stress: Any = None,
) -> dict[str, Any]:
    rec: dict[str, Any] = {"stress_hourly": stress_by_hour(stress)}

    if isinstance(stats, dict):
        rec.update(
            steps=stats.get("totalSteps"),
            rhr=stats.get("restingHeartRate"),
            stress_avg=stats.get("averageStressLevel"),
            bb_high=stats.get("bodyBatteryHighestValue"),
            bb_low=stats.get("bodyBatteryLowestValue"),
            bb_charged=stats.get("bodyBatteryChargedValue"),
            bb_drained=stats.get("bodyBatteryDrainedValue"),
            kcal_active=stats.get("activeKilocalories"),
            intensity_min=(stats.get("moderateIntensityMinutes") or 0)
            + 2 * (stats.get("vigorousIntensityMinutes") or 0)
            if stats.get("moderateIntensityMinutes") is not None
            or stats.get("vigorousIntensityMinutes") is not None
            else None,
            spo2_avg=stats.get("averageSpo2"),
            resp_avg=stats.get("avgWakingRespirationValue"),
        )

    dto = dig(sleep, "dailySleepDTO")
    if isinstance(dto, dict) and dto.get("sleepTimeSeconds"):
        rec.update(
            sleep_h=_round(dto["sleepTimeSeconds"] / 3600, 2),
            sleep_deep_h=_round((dto.get("deepSleepSeconds") or 0) / 3600, 2),
            sleep_rem_h=_round((dto.get("remSleepSeconds") or 0) / 3600, 2),
            sleep_light_h=_round((dto.get("lightSleepSeconds") or 0) / 3600, 2),
            sleep_awake_h=_round((dto.get("awakeSleepSeconds") or 0) / 3600, 2),
            sleep_score=dig(dto, "sleepScores", "overall", "value"),
            sleep_stress=_round(dto.get("avgSleepStress")),
            sleep_start=_local_hhmm(dto.get("sleepStartTimestampLocal")),
            sleep_end=_local_hhmm(dto.get("sleepEndTimestampLocal")),
        )
        if rec.get("rhr") is None:
            rec["rhr"] = dig(sleep, "restingHeartRate")

    summary = dig(hrv, "hrvSummary")
    if isinstance(summary, dict):
        rec.update(
            hrv=summary.get("lastNightAvg"),
            hrv_weekly=summary.get("weeklyAvg"),
            hrv_status=summary.get("status"),
            hrv_base_low=dig(summary, "baseline", "balancedLow"),
            hrv_base_high=dig(summary, "baseline", "balancedUpper"),
        )
    elif isinstance(sleep, dict) and sleep.get("avgOvernightHrv"):
        rec["hrv"] = _round(sleep["avgOvernightHrv"])

    tr = readiness[0] if isinstance(readiness, list) and readiness else readiness
    if isinstance(tr, dict):
        rec.update(
            readiness=tr.get("score"),
            readiness_level=tr.get("level"),
            readiness_feedback=tr.get("feedbackShort"),
            recovery_time_h=_round((tr.get("recoveryTime") or 0) / 60) if tr.get("recoveryTime") is not None else None,
        )

    if isinstance(training_status, dict):
        status = _primary_device_entry(dig(training_status, "mostRecentTrainingStatus", "latestTrainingStatusData"))
        if status:
            acute = status.get("acuteTrainingLoadDTO") or {}
            rec.update(
                training_status=status.get("trainingStatusFeedbackPhrase"),
                acute_load=acute.get("dailyTrainingLoadAcute"),
                chronic_load=acute.get("dailyTrainingLoadChronic"),
                acwr=acute.get("dailyAcuteChronicWorkloadRatio"),
            )
        rec.update(
            vo2max_run=dig(training_status, "mostRecentVO2Max", "generic", "vo2MaxPreciseValue")
            or dig(training_status, "mostRecentVO2Max", "generic", "vo2MaxValue"),
            vo2max_bike=dig(training_status, "mostRecentVO2Max", "cycling", "vo2MaxPreciseValue")
            or dig(training_status, "mostRecentVO2Max", "cycling", "vo2MaxValue"),
        )
        balance = _primary_device_entry(
            dig(training_status, "mostRecentTrainingLoadBalance", "metricsTrainingLoadBalanceDTOMap")
        )
        if balance:
            rec.update(
                load_aerobic_low=_round(balance.get("monthlyLoadAerobicLow"), 0),
                load_aerobic_high=_round(balance.get("monthlyLoadAerobicHigh"), 0),
                load_anaerobic=_round(balance.get("monthlyLoadAnaerobic"), 0),
                load_balance=balance.get("trainingBalanceFeedbackPhrase"),
            )

    return _drop_none(rec)


def extract_activity(act: dict[str, Any]) -> dict[str, Any]:
    type_key = dig(act, "activityType", "typeKey", default="other")
    sport = classify_sport(type_key)
    distance_km = _round((act.get("distance") or 0) / 1000, 2)
    # Endurance: moving time. Strength & co: elapsed time - "moving" time drops the rests between sets.
    if sport in ("run", "bike", "swim"):
        duration_s = act.get("movingDuration") or act.get("duration") or 0
    else:
        duration_s = act.get("duration") or act.get("elapsedDuration") or act.get("movingDuration") or 0
    speed = act.get("averageSpeed")  # m/s
    pace = None
    if speed:
        if sport == "run":
            pace = _round(1000 / speed / 60, 2)  # min/km
        elif sport == "swim":
            pace = _round(100 / speed / 60, 2)  # min/100m
        elif sport == "bike":
            pace = _round(speed * 3.6, 1)  # km/h
    start = act.get("startTimeLocal") or ""
    return _drop_none(
        {
            "id": str(act.get("activityId")),
            "date": start[:10],
            "start": start,
            "name": act.get("activityName"),
            "type": type_key,
            "sport": sport,
            "distance_km": distance_km or None,
            "duration_min": _round(duration_s / 60),
            "pace": pace,
            "avg_hr": _round(act.get("averageHR"), 0),
            "max_hr": _round(act.get("maxHR"), 0),
            "elev_gain_m": _round(act.get("elevationGain"), 0),
            "training_load": _round(act.get("activityTrainingLoad")),
            "aerobic_te": _round(act.get("aerobicTrainingEffect")),
            "anaerobic_te": _round(act.get("anaerobicTrainingEffect")),
            "te_label": act.get("trainingEffectLabel"),
            "avg_power": _round(act.get("avgPower"), 0),
            "norm_power": _round(act.get("normPower"), 0),
            "cadence": _round(
                act.get("averageRunningCadenceInStepsPerMinute") or act.get("averageBikingCadenceInRevPerMinute"), 0
            ),
            "gct_ms": _round(_first(act, "avgGroundContactTime", "groundContactTime"), 0),
            "gct_balance": _round(_first(act, "avgGroundContactBalance", "groundContactBalance"), 1),
            "stride_cm": _round(_first(act, "avgStrideLength", "strideLength"), 0),
            "vert_osc_cm": _round(_first(act, "avgVerticalOscillation", "verticalOscillation"), 1),
            "vert_ratio": _round(_first(act, "avgVerticalRatio", "verticalRatio"), 1),
            "swolf": _round(_first(act, "averageSwolf", "avgSwolf"), 0),
            "stroke_rate": _round(act.get("averageSwimCadenceInStrokesPerMinute"), 0),
            "kcal": _round(act.get("calories"), 0),
            "vo2max": act.get("vO2MaxValue"),
        }
    )


def _first(act: dict[str, Any], *keys: str) -> float | None:
    """First positive number among `keys` (Garmin names running dynamics differently per endpoint)."""
    for k in keys:
        v = act.get(k)
        if isinstance(v, (int, float)) and v > 0:
            return v
    return None


def _find_number(obj: Any, *keys: str) -> float | None:
    """First positive number under any of `keys`, searched recursively (Garmin payload shapes vary)."""
    if isinstance(obj, dict):
        for k in keys:
            v = obj.get(k)
            if isinstance(v, (int, float)) and v > 0:
                return float(v)
        for v in obj.values():
            found = _find_number(v, *keys)
            if found:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = _find_number(v, *keys)
            if found:
                return found
    return None


def extract_thresholds(lactate: Any, ftp: Any) -> dict[str, Any]:
    """Running lactate threshold (heart rate, speed) and cycling FTP as detected by the watch."""
    out: dict[str, Any] = {}
    lt = lactate.get("speed_and_heart_rate") if isinstance(lactate, dict) else lactate
    hr = _find_number(lt, "heartRate", "hearRate")
    if hr and 100 <= hr <= 220:
        out["lthr_run"] = int(hr)
    speed = _find_number(lt, "speed")
    if speed:
        speed = speed * 10 if speed < 1.5 else speed  # Garmin reports this in 10 m/s units
        if 1.5 <= speed <= 7:
            out["lt_speed_mps"] = round(speed, 3)
    watts = _find_number(ftp, "functionalThresholdPower", "ftp")
    if watts and 50 <= watts <= 600:
        out["ftp_bike"] = int(watts)
    return out


def extract_race_predictions(raw: Any) -> dict[str, Any] | None:
    entry = raw[-1] if isinstance(raw, list) and raw else raw
    if not isinstance(entry, dict):
        return None
    out = _drop_none(
        {
            "date": entry.get("calendarDate"),
            "5k_s": entry.get("time5K"),
            "10k_s": entry.get("time10K"),
            "half_s": entry.get("timeHalfMarathon"),
            "marathon_s": entry.get("timeMarathon"),
        }
    )
    return out if len(out) > 1 else None


def extract_race_prediction_history(raw: Any) -> dict[str, dict[str, Any]]:
    """Daily race predictions (list of entries) -> {date: {5k_s, 10k_s, half_s, marathon_s}}."""
    out: dict[str, dict[str, Any]] = {}
    for entry in raw if isinstance(raw, list) else []:
        pred = extract_race_predictions(entry)
        if pred and pred.get("date"):
            out[pred.pop("date")] = pred
    return out


def extract_weights(raw: Any) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for entry in dig(raw, "dateWeightList", default=[]) or []:
        day = entry.get("calendarDate")
        if day and entry.get("weight"):
            out[day] = _drop_none(
                {"weight_kg": _round(entry["weight"] / 1000), "body_fat": _round(entry.get("bodyFat"))}
            )
    return out


# ---------------------------------------------------------------- client


def login(tokens: str | None, email: str | None, password: str | None):
    """Log in with stored tokens (preferred) or credentials. Returns a Garmin client."""
    from garminconnect import Garmin

    if tokens:
        try:
            client = Garmin()
            client.login(tokens)
            return client
        except Exception as exc:  # noqa: BLE001
            log.warning("Token login failed (%s); falling back to credentials", type(exc).__name__)
    if not (email and password):
        raise RuntimeError(
            "No valid Garmin tokens and no GARMIN_EMAIL/GARMIN_PASSWORD. "
            "Run `python scripts/garmin_login.py` locally to create tokens."
        )
    client = Garmin(email, password)
    client.login()
    return client


def export_tokens(client) -> str:
    return client.client.dumps()


def _safe(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    from garminconnect import GarminConnectAuthenticationError

    try:
        return fn(*args, **kwargs)
    except GarminConnectAuthenticationError:
        raise
    except Exception as exc:  # noqa: BLE001
        log.warning("%s%s failed: %s", getattr(fn, "__name__", fn), args, exc)
        return None


ACTIVITY_SCHEMA = 3  # bump when extract_activity gains fields, to refetch history once


def sync(client, store: dict[str, Any], days: int, today: date, pause: float = 0.3) -> None:
    """Fetch the last `days` days (inclusive of today) and merge into `store`."""
    start = today - timedelta(days=days - 1)
    daily = store.setdefault("daily", {})
    for i in range(days):
        day = (start + timedelta(days=i)).isoformat()
        rec = extract_daily(
            stats=_safe(client.get_stats, day),
            sleep=_safe(client.get_sleep_data, day),
            hrv=_safe(client.get_hrv_data, day),
            readiness=_safe(client.get_training_readiness, day),
            training_status=_safe(client.get_training_status, day),
            stress=_safe(client.get_stress_data, day),
        )
        if rec:
            daily[day] = {**daily.get(day, {}), **rec}
        log.info("daily %s: %d fields", day, len(rec))
        time.sleep(pause)

    # Refetch older activities once when the stored ones predate new fields (e.g. running dynamics)
    act_start = start if store.get("activity_schema", 0) >= ACTIVITY_SCHEMA else min(start, today - timedelta(days=120))
    raw_acts = _safe(client.get_activities_by_date, act_start.isoformat(), today.isoformat())
    if raw_acts is not None:
        store["activity_schema"] = ACTIVITY_SCHEMA
    raw_acts = raw_acts or []
    activities = store.setdefault("activities", {})
    for raw in raw_acts:
        act = extract_activity(raw)
        if act.get("id") and act["id"] != "None":
            activities[act["id"]] = act
    log.info("activities: %d fetched, %d total", len(raw_acts), len(activities))

    for day, weight in extract_weights(_safe(client.get_body_composition, start.isoformat(), today.isoformat())).items():
        daily.setdefault(day, {}).update(weight)

    thresholds = extract_thresholds(
        _safe(client.get_lactate_threshold) if hasattr(client, "get_lactate_threshold") else None,
        _safe(client.get_cycling_ftp) if hasattr(client, "get_cycling_ftp") else None)
    if thresholds:
        store["thresholds"] = {**store.get("thresholds", {}), **thresholds}
        log.info("thresholds: %s", thresholds)

    preds = extract_race_predictions(_safe(client.get_race_predictions))
    if preds:
        store["race_predictions"] = preds

    history = extract_race_prediction_history(_safe(
        client.get_race_predictions, (today - timedelta(days=PREDICTION_HISTORY_DAYS)).isoformat(), today.isoformat(), "daily"))
    store.setdefault("race_prediction_history", {}).update(history)
    log.info("race prediction history: %d days fetched", len(history))

    if hasattr(client, "get_gear_list"):
        gear = extract_gear(_safe(client.get_gear_list, 0, 50), lambda uid: _safe(client.get_gear_stats, uid))
        if gear:
            store["gear"] = gear
        log.info("gear: %d items", len(gear))


def extract_gear(items: Any, stats: Callable[[str], Any] | None = None) -> list[dict[str, Any]]:
    """Shoes and bikes with their distance; `stats(uuid)` fills in the distance when the list lacks it."""
    if isinstance(items, dict):
        items = items.get("gearList") or items.get("items") or []
    out = []
    for g in items or []:
        if not isinstance(g, dict):
            continue
        uid = str(g.get("uuid") or g.get("gearUUID") or g.get("uuidV2") or g.get("gearPk") or "")
        gtype = str(g.get("gearTypeName") or g.get("gearType") or g.get("gearTypeKey") or "").lower()
        kind = "shoes" if "shoe" in gtype else "bike" if "bike" in gtype or "bicycle" in gtype else "other"
        meters = _first(g, "totalDistance", "distance")
        if meters is None and stats and uid and kind == "shoes":
            st = stats(uid) or (stats(uid.replace("-", "")) if "-" in uid else None) or {}
            meters = _first(st, "totalDistance", "distance") if isinstance(st, dict) else None
        name = g.get("displayName") or g.get("customMakeModel") or " ".join(
            str(x) for x in (g.get("gearMakeName"), g.get("gearModelName")) if x and str(x).lower() != "other") or "Gear"
        max_m = _first(g, "maximumMeters", "maxDistance")
        out.append(_drop_none({
            "id": uid or name, "name": str(name)[:60], "kind": kind,
            "km": _round(meters / 1000, 0) if meters else 0,
            "max_km": _round(max_m / 1000, 0) if max_m else None,
            "retired": str(g.get("gearStatusName") or g.get("gearStatus") or "").lower() == "retired" or None,
            "since": str(g.get("dateBegin") or "")[:10] or None,
        }))
    return out
