"""End-to-end pipeline: Garmin sync -> metrics -> AI coach -> encrypted store (-> static site).

Usage:
    python -m coach.pipeline [--user ID] [--days N] [--note "felt tired"] [--no-ai] [--demo] [--site _site]

Users: one config/users/<id>.yaml per user (<id> = dashboard login name). Data lives in data/<id>/.
Per-user secrets carry the upper-case user suffix, e.g. DASHBOARD_PASSWORD_ANNA (list them in the
workflow env); the user marked `primary: true` may also use the plain names.

Environment (per user):
    DASHBOARD_PASSWORD   required - encrypts the user's data store; typed into the dashboard
    GARMIN_TOKEN_KEY     random secret encrypting the rotating Garmin tokens in data/<id>/garmin_tokens.enc
    GARMIN_TOKENS        initial token JSON from scripts/garmin_login.py (bootstrap)
    GARMIN_EMAIL / GARMIN_PASSWORD   optional fallback (fails if your account uses MFA)
Environment (shared):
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
import re
import shutil
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

from . import ai, crypto, garmin_workout, metrics
from . import settings as settings_mod

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
CONFIG_DIR = ROOT / "config" / "users"
USER_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
WEB_DIR = ROOT / "web"

INITIAL_BACKFILL_DAYS = 120
RETENTION_DAYS = 730
COACH_HISTORY_DAYS = 60

log = logging.getLogger("coach")


def list_users() -> list[str]:
    return sorted(p.stem for p in CONFIG_DIR.glob("*.yaml") if USER_RE.match(p.stem))


def primary_user() -> str:
    users = list_users()
    return next((u for u in users if load_config(u).get("primary")), users[0])


def load_config(user: str | None = None) -> dict[str, Any]:
    path = CONFIG_DIR / f"{user or primary_user()}.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


@dataclass
class User:
    id: str
    config: dict[str, Any]
    demo: bool = False

    def secret(self, name: str) -> str | None:
        """NAME_<ID> first; the primary user may also use the plain NAME (single-user setup)."""
        keys = [f"{name}_{self.id.upper().replace('-', '_')}"] + ([name] if self.config.get("primary") else [])
        return next((v for k in keys if (v := os.getenv(k))), None)

    @property
    def password(self) -> str | None:
        return self.secret("DASHBOARD_PASSWORD")

    @property
    def store_path(self) -> Path:
        return DATA_DIR / self.id / ("demo-store.enc" if self.demo else "store.enc")

    @property
    def tokens_path(self) -> Path:
        return DATA_DIR / self.id / "garmin_tokens.enc"


def local_today(config: dict[str, Any]) -> date:
    tz = os.getenv("COACH_TIMEZONE") or config.get("coach", {}).get("timezone") or "Europe/Vienna"
    return datetime.now(ZoneInfo(tz)).date()


def parse_mood(value: Any) -> int | None:
    try:
        mood = int(value)
    except (TypeError, ValueError):
        return None
    return mood if 1 <= mood <= 5 else None


FUEL_CHOICES = ("nothing", "too_little", "right", "too_much", "unhealthy")


def parse_fuel(value: Any) -> str | None:
    return value if value in FUEL_CHOICES else None


def prune(store: dict[str, Any], today: date) -> None:
    cutoff = (today - timedelta(days=RETENTION_DAYS)).isoformat()
    store["daily"] = {d: v for d, v in store.get("daily", {}).items() if d >= cutoff}
    store["activities"] = {k: a for k, a in store.get("activities", {}).items() if a.get("date", "") >= cutoff}
    hist_cut = (today - timedelta(days=COACH_HISTORY_DAYS)).isoformat()
    store["coach_history"] = {d: v for d, v in store.get("coach_history", {}).items() if d >= hist_cut}
    for key in ("race_prediction_history", "outlook_history", "mood", "fuel"):
        store[key] = {d: v for d, v in store.get(key, {}).items() if d >= cutoff}


def record_outlook(store: dict[str, Any]) -> None:
    """Compact per-day log of the AI race verdicts (outlives the 60-day coach history)."""
    hist = store.setdefault("outlook_history", {})
    for day, coach in (store.get("coach_history") or {}).items():
        items = coach.get("race_outlook") if isinstance(coach, dict) and coach.get("source") != "fallback" else None
        if items:
            hist[day] = [{"event": o.get("event"), "on_track": o.get("on_track")} for o in items]


def garmin_client(user: User):
    from . import garmin

    token_key = user.secret("GARMIN_TOKEN_KEY")
    tokens = None
    if token_key and user.tokens_path.exists():
        try:
            tokens = crypto.load_encrypted(user.tokens_path, token_key)
        except Exception:  # noqa: BLE001
            log.warning("Could not decrypt %s (wrong GARMIN_TOKEN_KEY?)", user.tokens_path)
    tokens = tokens or user.secret("GARMIN_TOKENS")

    return garmin.login(tokens, user.secret("GARMIN_EMAIL"), user.secret("GARMIN_PASSWORD"))


def save_garmin_tokens(client, user: User) -> None:
    """Garmin rotates refresh tokens - persist the fresh ones for the next run."""
    from . import garmin

    token_key = user.secret("GARMIN_TOKEN_KEY")
    if token_key:
        crypto.save_encrypted(user.tokens_path, garmin.export_tokens(client), token_key)
    else:
        log.warning("GARMIN_TOKEN_KEY not set for %s: refreshed tokens are not persisted", user.id)


def sync_garmin(store: dict[str, Any], days: int | None, today: date, user: User) -> None:
    from . import garmin

    client = garmin_client(user)
    if days is None:
        days = INITIAL_BACKFILL_DAYS if len(store.get("daily", {})) < 30 else 3
    log.info("Syncing %d days from Garmin Connect", days)
    garmin.sync(client, store, days, today)
    save_garmin_tokens(client, user)


def send_to_garmin(store: dict[str, Any], today: date, sent: dict[str, Any], client_factory=None,
                   user: User | None = None) -> dict[str, Any]:
    """Create + schedule a dashboard workout in Garmin Connect; the result is stored per workout key."""
    from . import garmin_workout

    workout = sent.get("workout") or {}
    key = str(sent.get("key") or "")[:200]
    pushes = store.setdefault("garmin_push", {})
    entry: dict[str, Any] = {"id": str(sent.get("id") or "")[:40], "at": datetime.now(ZoneInfo("UTC")).isoformat(timespec="seconds"),
                             "title": workout.get("title"), "workout_id": None, "date": None, "error": None}
    previous = (pushes.get(key) or {}).get("workout_ids") or (pushes.get(key) or {}).get("workout_id")
    try:
        for s in garmin_workout.sessions(workout):  # validate before logging in
            garmin_workout.build_workout(s)
        client = client_factory() if client_factory else garmin_client(user)
        summary = store.get("summary") or {}
        entry.update(garmin_workout.push(client, workout, summary.get("hr"), today, previous, zones=summary.get("zones"),
                                         indoor=bool((summary.get("availability") or {}).get("bike_indoor"))))
        if client_factory is None:
            save_garmin_tokens(client, user)
    except Exception as exc:  # noqa: BLE001
        log.exception("Sending the workout to Garmin failed")
        entry["error"] = f"{type(exc).__name__}: {str(exc)[:240]}"
        entry["workout_id"] = previous[0] if isinstance(previous, list) else previous
        if isinstance(previous, list):
            entry["workout_ids"] = previous
    pushes[key] = entry
    for old in sorted(pushes, key=lambda k: pushes[k].get("at") or "")[:-60]:
        pushes.pop(old)
    return entry


def keep_ai_coach(store: dict[str, Any], result: dict[str, Any], today: date) -> bool:
    """A rule-based result (AI off or failed) never replaces AI advice already generated for the same day."""
    if result.get("source") != "fallback":
        return False
    prev = (store.get("coach_history") or {}).get(today.isoformat())
    return isinstance(prev, dict) and prev.get("source") not in (None, "fallback") and store.get("coach") is not None


def run_coach(store: dict[str, Any], summary: dict[str, Any], config: dict[str, Any], today: date, use_ai: bool) -> dict[str, Any]:
    if not use_ai:
        return {**ai.fallback_coach(summary, today, "disabled"), "ai_pending": True,
                "ai_error": "The AI coach has not run yet today."}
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
            entry.update(a=str(result.get("answer") or ""), sessions=garmin_workout.split_advice(result).get("sessions") or [], source=result.get("source"))
        except Exception as exc:  # noqa: BLE001
            log.exception("AI chat failed")
            entry["error"] = ai.describe_error(exc)
    store["chat"] = [*(store.get("chat") or []), entry][-CHAT_KEEP:]
    return entry


def build_site(site_dir: Path, users: list[User]) -> None:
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
    token, repo = os.getenv("DISPATCH_TOKEN"), os.getenv("GITHUB_REPOSITORY", "")
    for user in users:  # each user's data sits in u/<login>/, encrypted with their own password
        password = user.password
        if not password or not user.store_path.exists():
            continue
        out = site_dir / "u" / user.id
        out.mkdir(parents=True, exist_ok=True)
        shutil.copy2(user.store_path, out / "store.enc")
        # Lets the dashboard trigger the workflow (feeling, chat, Garmin). Only deployed to Pages, never committed.
        if token:
            (out / "dispatch.enc").write_text(json.dumps(crypto.encrypt_json({"token": token, "repo": repo}, password)))
    (site_dir / ".nojekyll").write_text("")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--user", default="", help="login name to process (default: all users); required for notes/chat/Garmin")
    parser.add_argument("--days", type=int, help="days to (re)sync; default 3, or 120 on first run")
    parser.add_argument("--note", default="", help="how you feel today - passed to the AI coach")
    parser.add_argument("--note-enc", default="", help="note/mood encrypted by the dashboard (JSON envelope)")
    parser.add_argument("--chat-enc", default="", help="chat question encrypted by the dashboard (answer only, no sync)")
    parser.add_argument("--garmin-enc", default="", help="workout encrypted by the dashboard: create + schedule it in Garmin")
    parser.add_argument("--settings-enc", default="", help="training settings encrypted by the dashboard (saved, then replanned)")
    parser.add_argument("--mood", type=int, choices=range(1, 6), help="self-rated mood 1 (awful) - 5 (great)")
    parser.add_argument("--no-ai", action="store_true", help="skip the AI, use rule-based advice")
    parser.add_argument("--no-sync", action="store_true", help="skip Garmin sync, recompute from stored data")
    parser.add_argument("--demo", action="store_true", help="use synthetic data instead of Garmin")
    parser.add_argument("--today", help="override today's date (YYYY-MM-DD)")
    parser.add_argument("--site", type=Path, help="also build the static site into this directory")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    users = [User(u, load_config(u), args.demo) for u in list_users()]
    wanted = args.user.strip().lower()
    if wanted and wanted not in {u.id for u in users}:
        log.error("Unknown user %r - add config/users/%s.yaml", wanted, wanted)
        return 2
    personal = any(x.strip() for x in (args.note, args.note_enc, args.chat_enc, args.garmin_enc, args.settings_enc)) or args.mood
    if personal and not wanted and len(users) > 1:
        log.error("--user is required for notes, mood, chat and Garmin requests")
        return 2
    targets = [u for u in users if u.id == wanted or not wanted]
    done, failed = 0, []
    for user in targets:
        if not user.password:
            log.warning("Skipping %s: secret DASHBOARD_PASSWORD_%s is not set", user.id, user.id.upper())
            continue
        try:
            code = run_user(user, args)
        except Exception:  # noqa: BLE001 - one user's failure must not block the others
            log.exception("Pipeline failed for %s", user.id)
            code = 1
        done += 1
        if code:
            failed.append(user.id)
    if not done:
        log.error("No user processed - is DASHBOARD_PASSWORD (or DASHBOARD_PASSWORD_<USER>) set?")
        return 2
    if args.site:
        build_site(args.site, users)
        log.info("Built site in %s", args.site)
    if failed:
        print(f"::error::Pipeline failed for: {', '.join(failed)}")
        return 1 if wanted or len(failed) == done else 0
    return 0


def run_user(user: User, args: argparse.Namespace) -> int:
    password, config, store_path = user.password, user.config, user.store_path
    today = date.fromisoformat(args.today) if args.today else local_today(config)
    log.info("== %s ==", user.id)

    if args.demo:
        from . import demo

        store = demo.generate(today=today)
    else:
        store = crypto.load_encrypted(store_path, password, default={}) or {}
        quick = args.chat_enc.strip() or args.garmin_enc.strip() or args.settings_enc.strip()
        if not args.no_sync and not quick:  # answered from stored data
            sync_garmin(store, args.days, today, user)

    if args.settings_enc.strip():
        try:
            store["settings"] = settings_mod.sanitize(crypto.decrypt_json(json.loads(args.settings_enc), password))
            store["settings_saved_at"] = datetime.now(ZoneInfo("UTC")).isoformat(timespec="seconds")
        except Exception as exc:  # noqa: BLE001
            log.error("Could not decrypt the settings: %s", exc)
            return 1
    config = settings_mod.effective_config(config, store.get("settings"))

    note, mood, fuel = args.note.strip(), args.mood, {}
    if args.note_enc.strip():
        try:
            sent = crypto.decrypt_json(json.loads(args.note_enc), password)
            note = str(sent.get("note") or "").strip() or note
            mood = parse_mood(sent.get("mood")) or mood
            fuel = {k: v for k in ("food", "drink") if (v := parse_fuel(sent.get(k)))}
        except Exception as exc:  # noqa: BLE001
            log.warning("Could not decrypt the dashboard note: %s", exc)
    if note:
        store.setdefault("notes", {})[today.isoformat()] = note[:1000]
    if mood:
        store.setdefault("mood", {})[today.isoformat()] = mood
    for d, f in list((store.get("fuel") or {}).items()):  # drop the short-lived 1-5 ratings
        store["fuel"][d] = {k: v for k, v in f.items() if parse_fuel(v)}
        if not store["fuel"][d]:
            del store["fuel"][d]
    if fuel:  # rough feeling of eating and drinking today
        store.setdefault("fuel", {}).setdefault(today.isoformat(), {}).update(fuel)

    if args.garmin_enc.strip():
        try:
            sent = crypto.decrypt_json(json.loads(args.garmin_enc), password)
        except Exception as exc:  # noqa: BLE001
            log.error("Could not decrypt the workout: %s", exc)
            return 1
        entry = send_to_garmin(store, today, sent, user=user)
        log.info("Workout sent to Garmin: id %s on %s (error: %s)", entry["workout_id"], entry["date"], entry["error"])
        store["updated_at"] = entry["at"]
        crypto.save_encrypted(store_path, store, password)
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
        return 0

    summary = metrics.build_summary(store, config, today)
    result = garmin_workout.split_advice(run_coach(store, summary, config, today, use_ai=not args.no_ai))
    garmin_workout.split_advice(store.get("coach"))
    result["generated_at"] = datetime.now(ZoneInfo("UTC")).isoformat(timespec="seconds")

    store["summary"] = summary
    if keep_ai_coach(store, result, today):
        log.info("Keeping today's AI advice from %s (this run: %s)", store["coach"].get("generated_at"), result.get("ai_error"))
        if not result.get("ai_pending"):
            store["ai_failure"] = {"at": result["generated_at"], "error": result.get("ai_error")}
    else:
        store["coach"] = result
        history = store.setdefault("coach_history", {})
        prev = history.get(today.isoformat())
        if isinstance(prev, dict) and any(a.get("date") == today.isoformat() for a in (store.get("activities") or {}).values()):
            # Regenerated after today's session: "planned vs done" keeps comparing with the plan made before it.
            result = {**result, "planned_today": prev.get("planned_today") or prev.get("today"),
                      "planned_alternative": prev.get("planned_alternative") or prev.get("today_alternative")}
        history[today.isoformat()] = result
        if result.get("source") != "fallback":
            store.pop("ai_failure", None)
    record_outlook(store)
    store["config"] = {"events": summary["events"], "athlete_name": config.get("athlete", {}).get("name"), "user": user.id,
                       "settings": settings_mod.editable(config), "settings_saved_at": store.get("settings_saved_at"),
                       "from_data": metrics.values_from_data(store, config.get("athlete") or {}, today)}
    store["updated_at"] = result["generated_at"]
    prune(store, today)

    crypto.save_encrypted(store_path, store, password)
    log.info("Saved %s (coach source: %s)", store_path.name, result.get("source"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
