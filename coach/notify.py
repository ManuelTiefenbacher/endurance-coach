"""Web push notifications (iPhone home-screen app and Android) - nothing readable is stored in the repository.

* The dashboard subscribes a device and sends the subscription encrypted with the user's password (--push-enc).
  The workflow keeps it sealed in data/<login>/push.sealed (only SESSION_PRIVATE_KEY opens it), so messages can be
  sent later without the user's password.
* Runs queue messages (injury warnings, weekly review, race predictor changes, today's focus) sealed in
  data/<login>/push_queue.sealed and set `push_pending` in data/schedule.json. Messages are sent at once inside the
  notification window (07:00-21:30 local), otherwise the hourly check sends them in the morning.
* VAPID_PRIVATE_KEY (EC P-256 PEM) signs the messages; its public key is published as push-key.json.
  Create one with `python -m coach.notify --new-key`.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from . import crypto, schedule

log = logging.getLogger(__name__)

SUBS_FILE, QUEUE_FILE = "push.sealed", "push_queue.sealed"
MAX_DEVICES = 6
LOG_DAYS = 60
SPORT_ICON = {"run": "🏃", "bike": "🚴", "swim": "🏊", "brick": "🚴➜🏃", "strength": "🏋️", "mobility": "🧘", "rest": "😴"}
HARD = {"tempo", "threshold", "vo2max", "race-pace", "long"}


# ---------------------------------------------------------------- keys

def new_vapid_pem() -> str:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()


def vapid_public_key(pem: str) -> str:
    """Application server key for PushManager.subscribe: base64url of the uncompressed P-256 point."""
    from cryptography.hazmat.primitives import serialization

    key = serialization.load_pem_private_key(pem.encode(), None)
    raw = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def key_file(site_dir: Path) -> bool:
    pem = os.getenv("VAPID_PRIVATE_KEY")
    if not pem:
        return False
    (site_dir / "push-key.json").write_text(json.dumps({"key": vapid_public_key(pem)}), encoding="utf-8")
    return True


def _subject() -> str:
    owner, _, repo = os.getenv("GITHUB_REPOSITORY", "").partition("/")
    return f"https://{owner.lower()}.github.io" if owner and repo else "https://github.com"  # origin only (no path)


# ---------------------------------------------------------------- sealed files

def _read(path: Path, default: Any) -> Any:
    pem = os.getenv("SESSION_PRIVATE_KEY")
    if not (pem and path.exists()):
        return default
    try:
        return crypto.open_sealed(json.loads(path.read_text(encoding="utf-8")), pem)
    except Exception:  # noqa: BLE001 - e.g. rotated key
        log.warning("Could not open %s", path.name)
        return default


def _write(path: Path, obj: Any) -> bool:
    pem = os.getenv("SESSION_PRIVATE_KEY")
    if not pem:
        return False
    if not obj:
        path.unlink(missing_ok=True)
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(crypto.seal_json(obj, crypto.public_key_b64(pem))), encoding="utf-8")
    return True


def subscriptions(user_dir: Path) -> list[dict[str, Any]]:
    subs = _read(user_dir / SUBS_FILE, [])
    return subs if isinstance(subs, list) else []


def devices(user_dir: Path) -> int:
    return len(subscriptions(user_dir)) if (user_dir / SUBS_FILE).exists() else 0


def _valid_sub(sub: Any) -> dict[str, Any] | None:
    if not isinstance(sub, dict):
        return None
    keys = sub.get("keys") or {}
    endpoint = str(sub.get("endpoint") or "")
    if not endpoint.startswith("https://") or len(endpoint) > 1000:
        return None
    if not (isinstance(keys.get("p256dh"), str) and isinstance(keys.get("auth"), str)):
        return None
    return {"endpoint": endpoint, "keys": {"p256dh": keys["p256dh"][:200], "auth": keys["auth"][:100]}}


# ---------------------------------------------------------------- sending

def _send(sub: dict[str, Any], msg: dict[str, Any], vapid) -> str:
    from pywebpush import WebPushException, webpush

    payload = {k: msg.get(k) for k in ("title", "body", "url", "tag")}
    try:
        webpush({"endpoint": sub["endpoint"], "keys": sub["keys"]}, json.dumps(payload), vapid_private_key=vapid,
                vapid_claims={"sub": _subject()}, ttl=12 * 3600, timeout=20)
        return "ok"
    except WebPushException as exc:
        code = getattr(exc.response, "status_code", None)
        log.warning("Push failed (%s)", code)
        return "gone" if code in (404, 410) else "error"
    except Exception as exc:  # noqa: BLE001 - network
        log.warning("Push failed: %s", type(exc).__name__)
        return "error"


def send_all(user_dir: Path, msgs: list[dict[str, Any]]) -> dict[str, int]:
    """Send messages to every device of the user; devices the push service no longer knows are removed."""
    subs, pem = subscriptions(user_dir), os.getenv("VAPID_PRIVATE_KEY")
    res = {"sent": 0, "failed": 0, "removed": 0, "devices": len(subs)}
    if not (subs and msgs and pem):
        return res
    from py_vapid import Vapid

    vapid, keep = Vapid.from_pem(pem.encode()), []
    for sub in subs:
        status = "ok"
        for msg in msgs:
            status = _send(sub, msg, vapid)
            if status == "gone":
                break
            res["sent" if status == "ok" else "failed"] += 1
        if status == "gone":
            res["removed"] += 1
        else:
            keep.append(sub)
    if res["removed"]:
        _write(user_dir / SUBS_FILE, keep)
    res["devices"] = len(keep)
    return res


def handle_request(user_dir: Path, req: dict[str, Any]) -> dict[str, Any]:
    """subscribe / unsubscribe / test from the dashboard (already decrypted with the user's password)."""
    action, subs = req.get("action"), subscriptions(user_dir)
    if not (os.getenv("VAPID_PRIVATE_KEY") and os.getenv("SESSION_PRIVATE_KEY")):
        return {"ok": False, "message": "Push messages need the VAPID_PRIVATE_KEY and SESSION_PRIVATE_KEY secrets (see README)."}
    if action == "subscribe":
        sub = _valid_sub(req.get("sub"))
        if not sub:
            return {"ok": False, "message": "Invalid push subscription."}
        sub["device"] = str(req.get("device") or "")[:60]
        sub["added"] = datetime.now(ZoneInfo("UTC")).date().isoformat()
        subs = [s for s in subs if s["endpoint"] != sub["endpoint"]][-(MAX_DEVICES - 1):] + [sub]
        _write(user_dir / SUBS_FILE, subs)
        res = send_all(user_dir, [{"title": "🔔 Notifications are on", "body": "You will get injury warnings, the weekly "
                                   "review, race predictor changes and today's focus on this device.", "url": "./", "tag": "test"}])
        return {"ok": True, "message": f"Notifications enabled ({len(subs)} device{'s' if len(subs) != 1 else ''}).", **res}
    if action == "unsubscribe":
        endpoint = str(req.get("endpoint") or "")
        _write(user_dir / SUBS_FILE, [s for s in subs if s["endpoint"] != endpoint])
        return {"ok": True, "message": "Notifications disabled on this device.", "devices": devices(user_dir)}
    if action == "test":
        res = send_all(user_dir, [{"title": "🔔 Test message", "body": "Push messages from your endurance coach work.",
                                   "url": "./", "tag": "test"}])
        return {"ok": res["sent"] > 0, "message": f"Test sent to {res['sent']} device(s)." if res["sent"] else
                "No device reached - enable notifications again on your phone.", **res}
    return {"ok": False, "message": f"Unknown push action {action!r}."}


def enqueue(user_dir: Path, msgs: list[dict[str, Any]]) -> int:
    queue = _read(user_dir / QUEUE_FILE, [])
    queue = [m for m in queue if isinstance(m, dict)]
    keys = {m.get("key") for m in queue}
    queue += [m for m in msgs if m.get("key") not in keys]
    _write(user_dir / QUEUE_FILE, queue[-30:])
    return len(queue)


def flush(user_dir: Path, now_local: datetime, force: bool = False) -> dict[str, Any]:
    """Send waiting messages if it is daytime (or force); stale ones (e.g. yesterday's focus) are dropped."""
    queue = _read(user_dir / QUEUE_FILE, [])
    if not queue:
        return {"sent": 0, "waiting": 0}
    if not force and not schedule.push_window(now_local):
        return {"sent": 0, "waiting": len(queue)}
    today = now_local.date().isoformat()
    fresh = [m for m in queue if (m.get("expires") or today) >= today]
    res = send_all(user_dir, fresh)
    _write(user_dir / QUEUE_FILE, [])
    log.info("Push %s: %d sent, %d stale dropped", user_dir.name, res["sent"], len(queue) - len(fresh))
    return {**res, "waiting": 0}


def flush_due(data_dir: Path, schedule_path: Path, now: datetime | None = None) -> None:
    """Hourly: send the queues of users whose notification window is open."""
    if not (os.getenv("VAPID_PRIVATE_KEY") and os.getenv("SESSION_PRIVATE_KEY")):
        return
    now = now or datetime.now(ZoneInfo("UTC"))
    entries = schedule.load(schedule_path)
    for user in schedule.push_due(schedule_path, now):
        tz = ZoneInfo((entries.get(user) or {}).get("timezone") or "Europe/Vienna")
        try:
            res = flush(data_dir / user, now.astimezone(tz))
        except Exception:  # noqa: BLE001 - one user's failure must not block the others
            log.exception("Push flush failed for %s", user)
            continue
        if not res.get("waiting"):
            schedule.set_push_pending(schedule_path, user, False)


# ---------------------------------------------------------------- messages

def _hm(minutes: Any) -> str:
    m = int(round(float(minutes or 0)))
    return f"{m // 60}:{m % 60:02d} h" if m >= 60 else f"{m} min"


def _week_key(d: date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def todays_session(store: dict[str, Any], coach: dict[str, Any], today: date) -> dict[str, Any] | None:
    """Today's workout; a rule-based night run falls back to yesterday's AI plan for today."""
    if coach.get("source") == "fallback":
        prev = (store.get("coach_history") or {}).get((today - timedelta(days=1)).isoformat()) or {}
        planned = next((p for p in prev.get("plan") or [] if p.get("date") == today.isoformat()), None) if isinstance(prev, dict) else None
        if planned:
            return planned
    return coach.get("today")


def compose(store: dict[str, Any], summary: dict[str, Any], coach: dict[str, Any], today: date,
            focus: bool = False, weekly: bool = False) -> list[dict[str, Any]]:
    """New messages since the last run; store["push_log"] makes sure each one is sent once."""
    sent = store.setdefault("push_log", {})
    cutoff = (today - timedelta(days=LOG_DAYS)).isoformat()
    for k in [k for k, d in sent.items() if d < cutoff]:
        del sent[k]
    msgs: list[dict[str, Any]] = []

    def add(key: str, kind: str, title: str, body: str, url: str, days: int) -> None:
        if key in sent:
            return
        sent[key] = today.isoformat()
        msgs.append({"key": key, "kind": kind, "title": title, "body": body[:240], "url": url, "tag": kind,
                     "date": today.isoformat(), "expires": (today + timedelta(days=days)).isoformat()})

    for w in (summary.get("injury") or {}).get("warnings") or []:
        base = w["key"].rsplit("-", 1)[0]
        if w["level"] == "warn" and f"injury:{base}-high" in sent:
            continue
        add(f"injury:{w['key']}", "injury", f"{'🛑' if w['level'] == 'high' else '⚠️'} {w['title']}",
            f"{w['detail']} {w['advice']}", "./#sec-health", 3)

    state = store.setdefault("push_state", {}).setdefault("predictor", {})
    for p in summary.get("predictor") or []:
        if not p.get("status"):
            continue
        group = "off" if p["status"] == "behind" else "on"
        prev, state[p["event"]] = state.get(p["event"]), group
        if prev and prev != group:
            diff = p["diff_s"]
            gap = f"{'+' if diff > 0 else '-'}{abs(diff) // 60} min" if diff is not None else ""
            add(f"pred:{p['event']}:{today.isoformat()}:{group}", "predictor",
                f"{'🎯' if group == 'on' else '📉'} {p['event']}: {'back on track' if group == 'on' else 'goal at risk'}",
                f"Predicted {p['predicted']} vs goal {p['goal']} ({gap}) with today's fitness.", "./#sec-event", 3)

    if weekly and today.weekday() == 0:
        last = (today - timedelta(days=7)).isoformat()
        wk = next((w for w in (summary.get("adherence") or {}).get("weeks") or [] if w.get("week") == last), {})
        season = {w["week"]: w for w in (summary.get("season") or {}).get("weeks") or []}
        sl, sn = season.get(last) or {}, season.get(today.isoformat()) or {}
        vol = next((w for w in summary.get("weekly_volume") or [] if w.get("week") == last), {})
        done = vol.get("total_hours", sl.get("actual_h"))
        parts = [f"Last week: {done or 0:.1f} h" + (f" of {sl['target_h']} h" if sl.get("target_h") else "")
                 + (f", {wk['rate']} % of sessions done" if wk.get("rate") is not None else "") + "."]
        if sn:
            parts.append(f"This week: {sn['phase']}{' (recovery week)' if sn.get('down_week') else ''}, {sn['target_h']} h.")
        keys = [p for p in [coach.get("today"), *(coach.get("plan") or [])] if p and p.get("intensity") in HARD
                and (p.get("date") or today.isoformat()) < (today + timedelta(days=7)).isoformat()][:3]
        if keys:
            parts.append("Key sessions: " + "; ".join(
                f"{datetime.fromisoformat(p.get('date') or today.isoformat()).strftime('%a')} {p.get('title')}" for p in keys) + ".")
        if coach.get("weekly_focus"):
            parts.append(str(coach["weekly_focus"]))
        add(f"weekly:{_week_key(today)}", "weekly", "📅 Weekly review", " ".join(parts), "./#sec-coach", 1)

    if focus:
        s = todays_session(store, coach, today)
        if s:
            sport = s.get("sport") or "rest"
            icon = SPORT_ICON.get(sport, "🏅")
            if sport == "rest":
                title, body = f"{icon} Today: rest day", s.get("purpose") or s.get("title") or ""
            else:
                second = s.get("second") or {}
                title = f"{icon} Today: {s.get('title') or sport}"
                body = f"{sport.capitalize()} · {_hm(s.get('duration_min'))} · {s.get('intensity') or ''}" + (
                    f" + {second.get('sport')} {_hm(second.get('duration_min'))}" if second.get("sport") else "") + "."
            tf = coach.get("today_focus")
            tf = tf.get("title") if isinstance(tf, dict) else tf
            if tf:
                body += f" Focus: {tf}"
            add(f"focus:{today.isoformat()}", "focus", title, body, "./#sec-coach", 0)
    return msgs


READY = {  # generic texts only: the workflow passes login and kind, never health data
    "coach": ("✅ Coach updated", "New data and today's advice are ready."),
    "fallback": ("⚠️ Data updated, AI unavailable", "New data is ready; the advice is rule-based this time."),
    "settings": ("⚙️ Settings saved", "Your plan is updated with the new settings."),
    "chat": ("💬 The coach answered", "Open the dashboard to read the answer."),
    "garmin": ("⌚ Workout is in Garmin", "Sync your watch to get it."),
    "garmin-error": ("⌚ Garmin workout failed", "Open the dashboard for details."),
    "failed": ("❌ Update failed", "The run did not finish - open the dashboard for details."),
}


def send_ready(data_dir: Path, ready: str) -> dict[str, int] | None:
    """Push "new data ready" for '<login>:<kind>' after a dashboard-triggered run is deployed."""
    login, _, kind = ready.strip().partition(":")
    if kind not in READY or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", login) or not (data_dir / login).is_dir():
        log.info("No ready message for %r", ready)
        return None
    title, body = READY[kind]
    res = send_all(data_dir / login, [{"title": title, "body": body, "url": "./", "tag": "ready"}])
    log.info("Ready push %s (%s): %d sent", login, kind, res["sent"])
    return res


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if args[:1] == ["--ready"] and len(args) == 2:
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
        send_ready(Path(__file__).resolve().parent.parent / "data", args[1])
        return 0
    if args[:1] == ["--new-key"]:
        pem = new_vapid_pem()
        print(pem.strip())
        print(f"\npublic key: {vapid_public_key(pem)}", file=sys.stderr)
        return 0
    print("usage: python -m coach.notify --new-key          # prints a new VAPID_PRIVATE_KEY\n"
          "       python -m coach.notify --ready LOGIN:KIND   # push 'new data ready' (workflow deploy job)", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
