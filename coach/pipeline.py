"""End-to-end pipeline: Garmin sync -> metrics -> AI coach -> encrypted store (-> static site).

Usage:
    python -m coach.pipeline [--days N] [--note "felt tired"] [--no-ai] [--demo] [--site _site]

Environment:
    DASHBOARD_PASSWORD   required - encrypts the data store; you type it into the dashboard
    GARMIN_TOKEN_KEY     random secret encrypting the rotating Garmin tokens in data/garmin_tokens.enc
    GARMIN_TOKENS        initial token JSON from scripts/garmin_login.py (bootstrap)
    GARMIN_EMAIL / GARMIN_PASSWORD   optional fallback (fails if your account uses MFA)
    GEMINI_API_KEY       enables AI coaching via Google Gemini (free tier)
    ANTHROPIC_API_KEY    enables AI coaching via Anthropic Claude (paid)
                         without either key: rule-based fallback
    COACH_PROVIDER       optional: gemini | anthropic | auto (default: first key found, Gemini first)
    COACH_MODEL          optional model override
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import shutil
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

from . import ai, crypto, metrics

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
STORE_PATH = DATA_DIR / "store.enc"
DEMO_STORE_PATH = DATA_DIR / "demo-store.enc"
TOKENS_PATH = DATA_DIR / "garmin_tokens.enc"
CONFIG_PATH = ROOT / "config" / "athlete.yaml"
WEB_DIR = ROOT / "web"

INITIAL_BACKFILL_DAYS = 120
RETENTION_DAYS = 730
COACH_HISTORY_DAYS = 60

log = logging.getLogger("coach")


def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def local_today(config: dict[str, Any]) -> date:
    tz = os.getenv("COACH_TIMEZONE") or config.get("coach", {}).get("timezone") or "Europe/Vienna"
    return datetime.now(ZoneInfo(tz)).date()


def parse_mood(value: Any) -> int | None:
    try:
        mood = int(value)
    except (TypeError, ValueError):
        return None
    return mood if 1 <= mood <= 5 else None


def prune(store: dict[str, Any], today: date) -> None:
    cutoff = (today - timedelta(days=RETENTION_DAYS)).isoformat()
    store["daily"] = {d: v for d, v in store.get("daily", {}).items() if d >= cutoff}
    store["activities"] = {k: a for k, a in store.get("activities", {}).items() if a.get("date", "") >= cutoff}
    hist_cut = (today - timedelta(days=COACH_HISTORY_DAYS)).isoformat()
    store["coach_history"] = {d: v for d, v in store.get("coach_history", {}).items() if d >= hist_cut}
    for key in ("race_prediction_history", "outlook_history"):
        store[key] = {d: v for d, v in store.get(key, {}).items() if d >= cutoff}


def record_outlook(store: dict[str, Any]) -> None:
    """Compact per-day log of the AI race verdicts (outlives the 60-day coach history)."""
    hist = store.setdefault("outlook_history", {})
    for day, coach in (store.get("coach_history") or {}).items():
        items = coach.get("race_outlook") if isinstance(coach, dict) and coach.get("source") != "fallback" else None
        if items:
            hist[day] = [{"event": o.get("event"), "on_track": o.get("on_track")} for o in items]


def garmin_client():
    from . import garmin

    token_key = os.getenv("GARMIN_TOKEN_KEY")
    tokens = None
    if token_key and TOKENS_PATH.exists():
        try:
            tokens = crypto.load_encrypted(TOKENS_PATH, token_key)
        except Exception:  # noqa: BLE001
            log.warning("Could not decrypt %s (wrong GARMIN_TOKEN_KEY?)", TOKENS_PATH.name)
    tokens = tokens or os.getenv("GARMIN_TOKENS")

    return garmin.login(tokens, os.getenv("GARMIN_EMAIL"), os.getenv("GARMIN_PASSWORD"))


def save_garmin_tokens(client) -> None:
    """Garmin rotates refresh tokens - persist the fresh ones for the next run."""
    from . import garmin

    token_key = os.getenv("GARMIN_TOKEN_KEY")
    if token_key:
        crypto.save_encrypted(TOKENS_PATH, garmin.export_tokens(client), token_key)
    else:
        log.warning("GARMIN_TOKEN_KEY not set: refreshed tokens are not persisted")


def sync_garmin(store: dict[str, Any], days: int | None, today: date) -> None:
    from . import garmin

    client = garmin_client()
    if days is None:
        days = INITIAL_BACKFILL_DAYS if len(store.get("daily", {})) < 30 else 3
    log.info("Syncing %d days from Garmin Connect", days)
    garmin.sync(client, store, days, today)
    save_garmin_tokens(client)


def send_to_garmin(store: dict[str, Any], today: date, sent: dict[str, Any], client_factory=None) -> dict[str, Any]:
    """Create + schedule a dashboard workout in Garmin Connect; the result is stored per workout key."""
    from . import garmin_workout

    workout = sent.get("workout") or {}
    key = str(sent.get("key") or "")[:200]
    pushes = store.setdefault("garmin_push", {})
    entry: dict[str, Any] = {"id": str(sent.get("id") or "")[:40], "at": datetime.now(ZoneInfo("UTC")).isoformat(timespec="seconds"),
                             "title": workout.get("title"), "workout_id": None, "date": None, "error": None}
    previous = (pushes.get(key) or {}).get("workout_id")
    try:
        garmin_workout.build_workout(workout)  # validate before logging in
        client = (client_factory or garmin_client)()
        entry.update(garmin_workout.push(client, workout, (store.get("summary") or {}).get("hr"), today, previous))
        if client_factory is None:
            save_garmin_tokens(client)
    except Exception as exc:  # noqa: BLE001
        log.exception("Sending the workout to Garmin failed")
        entry["error"] = f"{type(exc).__name__}: {str(exc)[:240]}"
        entry["workout_id"] = previous
    pushes[key] = entry
    for old in sorted(pushes, key=lambda k: pushes[k].get("at") or "")[:-60]:
        pushes.pop(old)
    return entry


def run_coach(store: dict[str, Any], summary: dict[str, Any], config: dict[str, Any], today: date, use_ai: bool) -> dict[str, Any]:
    if not use_ai:
        return {**ai.fallback_coach(summary, today, "disabled"), "ai_error": "The AI was switched off for this run (no_ai)."}
    provider = ai.select_provider(config)
    if not provider:
        return {**ai.fallback_coach(summary, today, "no GEMINI_API_KEY / ANTHROPIC_API_KEY"),
                "ai_error": "No AI is configured (GEMINI_API_KEY / ANTHROPIC_API_KEY secret missing)."}
    try:
        return ai.ai_coach(ai.build_context(store, summary, config, today), config, provider)
    except Exception as exc:  # noqa: BLE001
        log.exception("AI coach failed")
        return {**ai.fallback_coach(summary, today, type(exc).__name__), "ai_error": ai.describe_error(exc)}


CHAT_KEEP = 100


def answer_chat(store: dict[str, Any], config: dict[str, Any], today: date, sent: dict[str, Any], use_ai: bool) -> dict[str, Any]:
    """Answer a dashboard chat question; the answer is stored but the daily plan stays untouched."""
    question = str(sent.get("q") or "").strip()[:2000]
    entry: dict[str, Any] = {"id": str(sent.get("id") or "")[:40], "at": datetime.now(ZoneInfo("UTC")).isoformat(timespec="seconds"),
                             "q": question, "a": None, "sessions": [], "source": None, "error": None}
    provider = ai.select_provider(config) if use_ai else None
    if not question:
        entry["error"] = "Empty question."
    elif not provider:
        entry["error"] = "No AI is configured (GEMINI_API_KEY / ANTHROPIC_API_KEY)." if use_ai else "AI disabled for this run."
    else:
        summary = store.get("summary") or metrics.build_summary(store, config, today)
        context = ai.build_context(store, summary, config, today)
        coach = store.get("coach") or {}
        context["current_coach"] = {k: coach.get(k) for k in ("readiness", "today_focus", "today", "today_alternative", "plan", "warnings")}
        context["chat_history"] = [{"q": c.get("q"), "a": c.get("a")} for c in (store.get("chat") or [])[-8:] if c.get("a")]
        try:
            result = ai.ai_chat(context, question, config, provider)
            entry.update(a=str(result.get("answer") or ""), sessions=result.get("sessions") or [], source=result.get("source"))
        except Exception as exc:  # noqa: BLE001
            log.exception("AI chat failed")
            entry["error"] = ai.describe_error(exc)
    store["chat"] = [*(store.get("chat") or []), entry][-CHAT_KEEP:]
    return entry


def build_site(site_dir: Path, store_path: Path, password: str | None = None) -> None:
    site_dir.mkdir(parents=True, exist_ok=True)
    for item in site_dir.iterdir():  # clear contents (removing the dir itself fails under OneDrive)
        shutil.rmtree(item) if item.is_dir() else item.unlink()
    shutil.copytree(WEB_DIR, site_dir, dirs_exist_ok=True)
    # Cache-bust assets so browsers never pair new HTML with a stale app.js/styles.css.
    index = site_dir / "index.html"
    html = index.read_text(encoding="utf-8")
    for asset in ("app.js", "styles.css"):
        digest = hashlib.sha256((site_dir / asset).read_bytes()).hexdigest()[:10]
        html = html.replace(f'"{asset}"', f'"{asset}?v={digest}"')
    index.write_text(html, encoding="utf-8")
    shutil.copy2(store_path, site_dir / "store.enc")
    # Lets the dashboard trigger the workflow (feeling input). Only deployed to Pages, never committed;
    # encrypted with the dashboard password like the data.
    token = os.getenv("DISPATCH_TOKEN")
    if token and password:
        repo = os.getenv("GITHUB_REPOSITORY", "")
        (site_dir / "dispatch.enc").write_text(json.dumps(crypto.encrypt_json({"token": token, "repo": repo}, password)))
    (site_dir / ".nojekyll").write_text("")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--days", type=int, help="days to (re)sync; default 3, or 120 on first run")
    parser.add_argument("--note", default="", help="how you feel today - passed to the AI coach")
    parser.add_argument("--note-enc", default="", help="note/mood encrypted by the dashboard (JSON envelope)")
    parser.add_argument("--chat-enc", default="", help="chat question encrypted by the dashboard (answer only, no sync)")
    parser.add_argument("--garmin-enc", default="", help="workout encrypted by the dashboard: create + schedule it in Garmin")
    parser.add_argument("--mood", type=int, choices=range(1, 6), help="self-rated mood 1 (awful) - 5 (great)")
    parser.add_argument("--no-ai", action="store_true", help="skip the AI, use rule-based advice")
    parser.add_argument("--no-sync", action="store_true", help="skip Garmin sync, recompute from stored data")
    parser.add_argument("--demo", action="store_true", help="use synthetic data instead of Garmin")
    parser.add_argument("--today", help="override today's date (YYYY-MM-DD)")
    parser.add_argument("--site", type=Path, help="also build the static site into this directory")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    password = os.getenv("DASHBOARD_PASSWORD")
    if not password:
        log.error("DASHBOARD_PASSWORD is not set")
        return 2

    config = load_config()
    today = date.fromisoformat(args.today) if args.today else local_today(config)

    store_path = DEMO_STORE_PATH if args.demo else STORE_PATH
    if args.demo:
        from . import demo

        store = demo.generate(today=today)
    else:
        store = crypto.load_encrypted(STORE_PATH, password, default={}) or {}
        if not args.no_sync and not args.chat_enc.strip() and not args.garmin_enc.strip():  # answered from stored data
            sync_garmin(store, args.days, today)

    note, mood = args.note.strip(), args.mood
    if args.note_enc.strip():
        try:
            sent = crypto.decrypt_json(json.loads(args.note_enc), password)
            note = str(sent.get("note") or "").strip() or note
            mood = parse_mood(sent.get("mood")) or mood
        except Exception as exc:  # noqa: BLE001
            log.warning("Could not decrypt the dashboard note: %s", exc)
    if note:
        store.setdefault("notes", {})[today.isoformat()] = note[:1000]
    if mood:
        store.setdefault("mood", {})[today.isoformat()] = mood

    if args.garmin_enc.strip():
        try:
            sent = crypto.decrypt_json(json.loads(args.garmin_enc), password)
        except Exception as exc:  # noqa: BLE001
            log.error("Could not decrypt the workout: %s", exc)
            return 1
        entry = send_to_garmin(store, today, sent)
        log.info("Workout sent to Garmin: id %s on %s (error: %s)", entry["workout_id"], entry["date"], entry["error"])
        store["updated_at"] = entry["at"]
        crypto.save_encrypted(store_path, store, password)
        if args.site:
            build_site(args.site, store_path, password)
        return 0

    if args.chat_enc.strip():
        try:
            sent = crypto.decrypt_json(json.loads(args.chat_enc), password)
        except Exception as exc:  # noqa: BLE001
            log.error("Could not decrypt the chat question: %s", exc)
            return 1
        entry = answer_chat(store, config, today, sent, use_ai=not args.no_ai)
        log.info("Chat answered (source: %s, error: %s)", entry["source"], entry["error"])
        store["updated_at"] = entry["at"]
        crypto.save_encrypted(store_path, store, password)
        if args.site:
            build_site(args.site, store_path, password)
        return 0

    summary = metrics.build_summary(store, config, today)
    result = run_coach(store, summary, config, today, use_ai=not args.no_ai)
    result["generated_at"] = datetime.now(ZoneInfo("UTC")).isoformat(timespec="seconds")

    store["summary"] = summary
    store["coach"] = result
    store.setdefault("coach_history", {})[today.isoformat()] = result
    record_outlook(store)
    store["config"] = {"events": summary["events"], "athlete_name": config.get("athlete", {}).get("name")}
    store["updated_at"] = result["generated_at"]
    prune(store, today)

    crypto.save_encrypted(store_path, store, password)
    log.info("Saved %s (coach source: %s)", store_path.name, result.get("source"))

    if args.site:
        build_site(args.site, store_path, password)
        log.info("Built site in %s", args.site)
    return 0


if __name__ == "__main__":
    sys.exit(main())
