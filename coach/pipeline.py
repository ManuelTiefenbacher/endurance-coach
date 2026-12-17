"""End-to-end pipeline: Garmin sync -> metrics -> AI coach -> encrypted store (-> static site).

Usage:
    python -m coach.pipeline [--user ID] [--days N] [--note "felt tired"] [--no-ai] [--scheduled] [--demo] [--site _site]

Users: one config/users/<id>.yaml per user (<id> = dashboard login name). Data lives in data/<id>/.
Per-user secrets carry the upper-case user suffix, e.g. DASHBOARD_PASSWORD_ANNA (list them in the
workflow env); the user marked `primary: true` may also use the plain names.

Environment (per user):
    DASHBOARD_PASSWORD   required - encrypts the user's data store; typed into the dashboard
    GARMIN_TOKEN_KEY     random secret encrypting the rotating Garmin tokens in data/<id>/garmin_tokens.enc
    GARMIN_TOKENS        initial token JSON from scripts/garmin_login.py (bootstrap)
    GARMIN_EMAIL / GARMIN_PASSWORD   optional fallback (fails if your account uses MFA)
Self-service accounts (`locked: true`, created in the dashboard by the primary user) need no
per-user secrets: their password arrives sealed for one run (--session-enc), see coach/accounts.py.
Environment (shared):
    SESSION_PRIVATE_KEY  RSA key (PEM) unsealing the dashboard's --session-enc payloads
    GEMINI_API_KEY       enables AI coaching via Google Gemini (free tier)
    ANTHROPIC_API_KEY    enables AI coaching via Anthropic Claude (paid)
                         without either key: rule-based fallback
    COACH_PROVIDER       optional: gemini | anthropic | auto (default: first key found, Gemini first)
    COACH_MODEL          optional model override
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import logging
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

from . import accounts, ai, crypto, garmin_workout, insights, metrics, notify, schedule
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
    session: dict[str, Any] | None = field(default=None, repr=False)  # unsealed dashboard payload of this run
    scheduled: bool = False  # this run is the user's daily run (sends "today's focus")
    outcome: str = ""  # what a dashboard-triggered run produced (push "new data ready" after deploy)

    @property
    def locked(self) -> bool:
        """Self-service account: everything is encrypted with the user's own password, no repo secrets."""
        return bool(self.config.get("locked"))

    def secret(self, name: str) -> str | None:
        """NAME_<ID> first; the primary user may also use the plain NAME (single-user setup)."""
        if self.locked:
            return None
        keys = [f"{name}_{self.id.upper().replace('-', '_')}"] + ([name] if self.config.get("primary") else [])
        return next((v for k in keys if (v := os.getenv(k))), None)

    @property
    def password(self) -> str | None:
        if self.locked:
            return (self.session or {}).get("password") or None
        return self.secret("DASHBOARD_PASSWORD")

    @property
    def token_key(self) -> str | None:
        return self.password if self.locked else self.secret("GARMIN_TOKEN_KEY")

    @property
    def dir(self) -> Path:
        return DATA_DIR / self.id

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

    token_key = user.token_key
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

    token_key = user.token_key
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
                                         indoor=bool((summary.get("availability") or {}).get("bike_indoor")),
                                         targets=summary.get("targets")))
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
                "ai_error": config.get("_no_ai_hint") or "No AI is configured (GEMINI_API_KEY / ANTHROPIC_API_KEY secret missing)."}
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
        entry["error"] = (config.get("_no_ai_hint") or "No AI is configured (GEMINI_API_KEY / ANTHROPIC_API_KEY).") if use_ai else "AI disabled for this run."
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
    accounts.public_key_file(site_dir)
    notify.key_file(site_dir)
    for user in users:  # each user's data sits in u/<login>/, encrypted with their own password
        password = user.password
        if not user.store_path.exists() or not (password or user.locked):
            continue
        out = site_dir / "u" / user.id
        out.mkdir(parents=True, exist_ok=True)
        shutil.copy2(user.store_path, out / "store.enc")
        if user.locked:  # already encrypted with the user's password (written when the account was created / changed)
            dispatch_file = accounts.files(user.dir)["dispatch"]
            if dispatch_file.exists() and not user.demo:
                shutil.copy2(dispatch_file, out / "dispatch.enc")
            continue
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
    parser.add_argument("--session-enc", default="", help="sealed dashboard payload: password of a self-service account + action")
    parser.add_argument("--push-enc", default="", help="push notification request encrypted by the dashboard (subscribe/unsubscribe/test)")
    parser.add_argument("--nightly", action="store_true", help="the nightly run: queues today's focus for users without a daily run")
    parser.add_argument("--mood", type=int, choices=range(1, 6), help="self-rated mood 1 (awful) - 5 (great)")
    parser.add_argument("--scheduled", action="store_true", help="hourly check: run sync + AI for users whose daily run time is due")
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
    personal = any(x.strip() for x in (args.note, args.note_enc, args.chat_enc, args.garmin_enc, args.settings_enc,
                                       args.session_enc, args.push_enc)) or args.mood
    if personal and not wanted and len(users) > 1:
        log.error("--user is required for notes, mood, chat and Garmin requests")
        return 2
    targets = [u for u in users if u.id == wanted or not wanted]
    due: dict[str, str] = {}
    if args.scheduled:
        due = schedule.due(schedule_file(), {u.id for u in targets})
        log.info("Daily runs due: %s", ", ".join(due) or "none")
        targets, args.no_ai = [u for u in targets if u.id in due], False
        for user in targets:
            user.scheduled = True
            if user.locked and (pw := accounts.load_autorun(user.dir)):
                user.session = {"user": user.id, "password": pw}
    if args.session_enc.strip() and (code := attach_session(targets[0], args.session_enc)):
        return code
    done, failed = 0, []
    for user in targets:
        if not user.password:
            if user.locked:
                log.info("Skipping %s: self-service account without daily run, syncs when the user opens the dashboard", user.id)
            else:
                log.warning("Skipping %s: secret DASHBOARD_PASSWORD_%s is not set", user.id, user.id.upper())
            continue
        try:
            with accounts.ai_env(user.locked, user.dir, user.password):
                code = run_user(user, args)
            if user.locked and not code and not args.demo and user.store_path.exists():
                accounts.refresh_dispatch(user.dir, user.password, os.getenv("DISPATCH_TOKEN"), os.getenv("GITHUB_REPOSITORY", ""))
        except Exception:  # noqa: BLE001 - one user's failure must not block the others
            log.exception("Pipeline failed for %s", user.id)
            code = 1
        if user.id in due:  # once per day, also after a failure (no retry every hour)
            schedule.mark(schedule_file(), user.id, due[user.id])
        done += 1
        if code:
            failed.append(user.id)
        elif user.outcome and wanted and not args.scheduled and not args.demo:
            report_ready(user)
    if not done and not (not wanted and any(u.locked for u in users)) and not args.scheduled:
        log.error("No user processed - is DASHBOARD_PASSWORD (or DASHBOARD_PASSWORD_<USER>) set?")
        return 2
    if not args.demo:
        notify.flush_due(DATA_DIR, schedule_file())
    if args.site:
        # Re-read the user list: an admin run may have created or deleted an account.
        sessions = {u.id: u.session for u in users}
        users = [User(u, load_config(u), args.demo, sessions.get(u)) for u in list_users()]
        build_site(args.site, users)
        log.info("Built site in %s", args.site)
    if failed:
        print(f"::error::Pipeline failed for: {', '.join(failed)}")
        return 1 if wanted or len(failed) == done else 0
    return 0


def report_ready(user: User) -> None:
    """Tell the workflow's deploy job to push "new data ready" once the site is live (login and kind only)."""
    out = os.getenv("GITHUB_OUTPUT")
    if out and notify.devices(user.dir):
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"ready={user.id}:{user.outcome}\n")


def from_data(store: dict[str, Any], config: dict[str, Any], today: date) -> dict[str, Any]:
    """Values the settings' "Use from data" buttons show (Garmin data only, settings ignored)."""
    out = metrics.values_from_data(store, config.get("athlete") or {}, today)
    swims = [a for a in (store.get("activities") or {}).values() if a.get("sport") == "swim"
             and (a.get("date") or "") >= (today - timedelta(days=120)).isoformat()]
    css = insights.css_estimate(swims)
    out["css_swim"] = {"value": metrics.fmt_hms(css) if css else None,
                       "source": "97 % of your best swim pace ≥ 800 m (last 120 days)" if css else "no swims in the last 120 days"}
    return out


def queue_push(user: User, store: dict[str, Any], summary: dict[str, Any], config: dict[str, Any], today: date,
               args: argparse.Namespace) -> None:
    """Queue new push messages (sent now in the daytime, otherwise by the hourly check in the morning)."""
    n = notify.devices(user.dir)
    push = store.setdefault("push", {})
    push["devices"] = n
    if not n:
        return
    coach_cfg = config.get("coach") or {}
    daily_run = schedule.parse_time(coach_cfg.get("daily_run"))
    focus = user.scheduled or (args.nightly and not daily_run)
    # Accounts that are neither in the nightly run nor have a daily run get the weekly review with any Monday run.
    weekly = focus or (not daily_run and user.locked and not args.nightly)
    msgs = notify.compose(store, summary, store.get("coach") or {}, today, focus=focus, weekly=weekly)
    if not msgs:
        return
    notify.enqueue(user.dir, msgs)
    schedule.set_push_pending(schedule_file(), user.id, True, coach_cfg.get("timezone") or "Europe/Vienna")
    push["recent"] = ([{k: m[k] for k in ("title", "body", "kind", "date")} for m in msgs] + (push.get("recent") or []))[:12]
    log.info("Queued %d push message(s) for %s", len(msgs), user.id)


def schedule_file() -> Path:
    return DATA_DIR / "schedule.json"


def sync_schedule(user: User, config: dict[str, Any]) -> None:
    """Publish the user's daily run time to data/schedule.json (self-service accounts: also seal the password)."""
    coach_cfg = config.get("coach") or {}
    run_at = schedule.parse_time(coach_cfg.get("daily_run"))
    if user.locked:
        if run_at and not accounts.save_autorun(user.dir, user.password):
            log.warning("Daily run for %s needs the SESSION_PRIVATE_KEY secret", user.id)
            run_at = None
        if not run_at:
            accounts.remove_autorun(user.dir)
    schedule.update(schedule_file(), user.id, run_at, coach_cfg.get("timezone"))


def attach_session(user: User, raw: str) -> int:
    """Unseal the dashboard payload (password + optional account action) for the one requested user."""
    pem = os.getenv("SESSION_PRIVATE_KEY")
    if not pem:
        log.error("SESSION_PRIVATE_KEY is not set - cannot open the dashboard's sealed request")
        return 2
    try:
        sess = crypto.open_sealed(json.loads(raw), pem)
    except Exception as exc:  # noqa: BLE001
        log.error("Could not open the sealed request: %s", type(exc).__name__)
        return 2
    if not isinstance(sess, dict) or sess.get("user") != user.id:
        log.error("The sealed request is not for user %s", user.id)
        return 2
    accounts.mask(sess)
    if not user.locked:  # secret-based account (admin): the typed password must match the secret
        expected = user.secret("DASHBOARD_PASSWORD") or ""
        if not (expected and hmac.compare_digest(str(sess.get("password") or ""), expected)):
            log.error("Wrong password in the sealed request for %s", user.id)
            return 2
    user.session = sess
    return 0


def account_action(user: User, store: dict[str, Any], sess: dict[str, Any]) -> bool:
    """Handle an account action of the sealed request. Returns True when a Garmin sync should follow."""
    action, account, sync_after = sess.get("action"), store.setdefault("account", {}), False
    try:
        if action in ("admin_create", "admin_delete"):
            if not user.config.get("primary"):
                raise ValueError("Only the admin can manage accounts.")
            if action == "admin_create":
                msg = accounts.create_account(CONFIG_DIR, DATA_DIR, sess.get("id"), sess.get("name"), sess.get("new_password"),
                                              timezone=(user.config.get("coach") or {}).get("timezone"),
                                              token=os.getenv("DISPATCH_TOKEN"), repo=os.getenv("GITHUB_REPOSITORY", ""))
            else:
                msg = accounts.delete_account(CONFIG_DIR, DATA_DIR, sess.get("id"))
        elif not user.locked:
            raise ValueError("This account is managed with repository secrets.")
        elif action == "password":
            msg = accounts.change_password(user.dir, user.password, sess.get("new_password"), store)
            user.session["password"] = sess["new_password"]
        elif action == "ai_key":
            msg = accounts.set_ai_key(user.dir, user.password, sess.get("gemini_key"))
            account["ai_key"] = bool(str(sess.get("gemini_key") or "").strip())
        else:
            status = (accounts.garmin_connect(user.dir, user.password, sess.get("garmin_email"), sess.get("garmin_password"))
                      if action == "garmin" else accounts.garmin_mfa(user.dir, user.password, sess.get("mfa_code")))
            account["garmin"] = status
            msg, sync_after = status["message"], status["status"] == "ok"
            if not sync_after:
                account["last"] = {"action": action, "ok": status["status"] == "needs_mfa", "message": msg, "at": accounts.now_iso()}
                return False
        account["last"] = {"action": action, "ok": True, "message": msg, "at": accounts.now_iso()}
    except ValueError as exc:
        account["last"] = {"action": action, "ok": False, "message": str(exc), "at": accounts.now_iso()}
    log.info("Account action %s: %s", action, account["last"]["message"])
    return sync_after


def run_user(user: User, args: argparse.Namespace) -> int:
    password, config, store_path = user.password, user.config, user.store_path
    today = date.fromisoformat(args.today) if args.today else local_today(config)
    log.info("== %s ==", user.id)
    sess = user.session or {}

    if args.demo:
        from . import demo

        store = demo.generate(today=today)
    else:
        try:
            store = crypto.load_encrypted(store_path, password, default={}) or {}
        except Exception:  # noqa: BLE001
            log.error("Could not decrypt the data of %s (wrong password?)", user.id)
            return 1
    account = store.setdefault("account", {})
    account.update(locked=user.locked, admin=bool(config.get("primary")))
    if user.locked and not args.demo:
        account["ai_key"] = bool(accounts.load_keys(user.dir, password).get("gemini"))
    if config.get("primary"):
        store["accounts"] = accounts.list_accounts(CONFIG_DIR)
    if sess.get("action") in accounts.ACTIONS:
        if not account_action(user, store, sess):
            password = user.password  # changed by a password action
            if config.get("primary"):
                store["accounts"] = accounts.list_accounts(CONFIG_DIR)
            store["updated_at"] = accounts.now_iso()
            if not args.demo:
                crypto.save_encrypted(store_path, store, password)
            return 0
    if not args.demo:
        quick = args.chat_enc.strip() or args.garmin_enc.strip() or args.settings_enc.strip() or args.push_enc.strip()
        if not args.no_sync and not quick:  # answered from stored data
            if not user.locked:
                sync_garmin(store, args.days, today, user)
            elif not user.tokens_path.exists():
                log.info("%s has not connected Garmin yet - no sync", user.id)
            else:
                try:
                    sync_garmin(store, args.days, today, user)
                    account["garmin"] = {**(account.get("garmin") or {}), "status": "ok", "synced_at": accounts.now_iso()}
                except Exception as exc:  # noqa: BLE001 - keep the stored data; the dashboard asks to reconnect
                    log.warning("Garmin sync failed for %s: %s", user.id, type(exc).__name__)
                    account["garmin"] = {"status": "error", "at": accounts.now_iso(),
                                         "message": "Garmin sync failed – the sign-in may have expired. Connect Garmin again."}

    if args.settings_enc.strip():
        try:
            store["settings"] = settings_mod.sanitize(crypto.decrypt_json(json.loads(args.settings_enc), password))
            store["settings_saved_at"] = datetime.now(ZoneInfo("UTC")).isoformat(timespec="seconds")
        except Exception as exc:  # noqa: BLE001
            log.error("Could not decrypt the settings: %s", exc)
            return 1
    config = settings_mod.effective_config(config, store.get("settings"))
    if not args.demo:
        sync_schedule(user, config)
    if user.locked and not os.getenv("GEMINI_API_KEY"):
        config["_no_ai_hint"] = accounts.NO_AI_HINT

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
        user.outcome = "garmin-error" if entry["error"] else "garmin"
        store["updated_at"] = entry["at"]
        crypto.save_encrypted(store_path, store, password)
        return 0

    if args.push_enc.strip():
        try:
            req = crypto.decrypt_json(json.loads(args.push_enc), password)
        except Exception as exc:  # noqa: BLE001
            log.error("Could not decrypt the push request: %s", exc)
            return 1
        res = notify.handle_request(user.dir, req if isinstance(req, dict) else {})
        log.info("Push %s: %s", req.get("action") if isinstance(req, dict) else "?", res["message"])
        push = store.setdefault("push", {})
        push.update(devices=notify.devices(user.dir), last={**res, "action": req.get("action"), "id": req.get("id"),
                                                            "at": accounts.now_iso()})
        store["updated_at"] = accounts.now_iso()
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
        user.outcome = "chat"
        store["updated_at"] = entry["at"]
        crypto.save_encrypted(store_path, store, password)
        return 0

    summary = metrics.build_summary(store, config, today)
    insights.analyse(store, summary, config, today)
    insights.record_predictions(store, summary["predictor"], today)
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
    for advice in (store.get("coach"), (store.get("coach_history") or {}).get(today.isoformat())):
        insights.align_outlook(advice, summary.get("predictor"))
    record_outlook(store)
    store["config"] = {"events": summary["events"], "athlete_name": config.get("athlete", {}).get("name"), "user": user.id,
                       "settings": settings_mod.editable(config), "settings_saved_at": store.get("settings_saved_at"),
                       "from_data": from_data(store, config, today)}
    store["updated_at"] = result["generated_at"]
    if not args.demo:
        queue_push(user, store, summary, config, today, args)
    prune(store, today)

    crypto.save_encrypted(store_path, store, password)
    log.info("Saved %s (coach source: %s)", store_path.name, result.get("source"))
    if args.settings_enc.strip():
        user.outcome = "settings"
    else:
        user.outcome = "fallback" if (store.get("coach") or {}).get("source") == "fallback" and not args.no_ai else "coach"
    return 0


if __name__ == "__main__":
    sys.exit(main())
