"""Self-service accounts ("locked" users) created by the admin from the dashboard.

A locked user's data, Garmin tokens and Gemini key are encrypted with *their own* dashboard password,
which is never stored: the dashboard seals it (plus any new credentials) for a single workflow run with
the public half of SESSION_PRIVATE_KEY. Consequence: locked users are skipped by the 01:00 run and
sync whenever they open the dashboard. The Garmin password itself is only used once to obtain tokens.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator
from zoneinfo import ZoneInfo

import yaml

from . import crypto

log = logging.getLogger(__name__)

USER_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
MIN_PASSWORD = 8
ACTIONS = {"password", "ai_key", "garmin", "garmin_mfa", "admin_create", "admin_delete"}
NO_AI_HINT = "No AI key yet: add your own free Gemini API key under 👤 Account to get AI coaching."
AI_ENV = ("GEMINI_API_KEY", "ANTHROPIC_API_KEY", "COACH_PROVIDER", "COACH_MODEL")


def now_iso() -> str:
    return datetime.now(ZoneInfo("UTC")).isoformat(timespec="seconds")


def secret_values(obj: Any) -> Iterator[str]:
    """Every string in a sealed session payload except the harmless ones - masked in the workflow log."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k not in ("user", "action", "id", "name"):
                yield from secret_values(v)
    elif isinstance(obj, str) and len(obj) >= 4:
        yield obj


def mask(session: dict[str, Any]) -> None:
    if os.getenv("GITHUB_ACTIONS"):
        for value in secret_values(session):
            print(f"::add-mask::{value}", flush=True)


def check_password(pw: Any) -> str | None:
    if not isinstance(pw, str) or len(pw) < MIN_PASSWORD:
        return f"The password needs at least {MIN_PASSWORD} characters."
    if len(pw) > 200:
        return "The password is too long."
    return None


# ---------------------------------------------------------------- admin: create / delete / list
def list_accounts(config_dir: Path) -> list[dict[str, Any]]:
    out = []
    for p in sorted(config_dir.glob("*.yaml")):
        if not USER_RE.match(p.stem):
            continue
        cfg = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        out.append({"id": p.stem, "name": (cfg.get("athlete") or {}).get("name"), "locked": bool(cfg.get("locked")),
                    "primary": bool(cfg.get("primary")), "created_at": cfg.get("created_at")})
    return out


def create_account(config_dir: Path, data_dir: Path, login: str, name: str, password: str, *,
                   timezone: str | None = None, token: str | None = None, repo: str = "") -> str:
    login = str(login or "").strip().lower()
    if not USER_RE.match(login):
        raise ValueError("Login names use 1-32 lower-case letters, digits, - or _ (starting with a letter or digit).")
    if (config_dir / f"{login}.yaml").exists() or (data_dir / login).exists():
        raise ValueError(f"The login “{login}” already exists.")
    if err := check_password(password):
        raise ValueError(err)
    name = str(name or "").strip()[:60] or login
    template = config_dir / "_template.yaml"
    cfg = (yaml.safe_load(template.read_text(encoding="utf-8")) if template.exists() else None) or {}
    created = now_iso()
    cfg.update(locked=True, created_at=created, events=[], notes="")
    cfg.setdefault("athlete", {})["name"] = name
    if timezone:
        cfg.setdefault("coach", {})["timezone"] = timezone
    header = (f"# Dashboard login \"{login}\", created by the admin on {created[:10]}.\n"
              "# locked: data, Garmin tokens and AI key are encrypted with the user's own password.\n"
              "# Training details are edited in the dashboard settings (stored encrypted, not here).\n")
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / f"{login}.yaml").write_text(header + yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), encoding="utf-8")
    store = {"account": {"locked": True, "must_change": True, "created_at": created}, "updated_at": created}
    crypto.save_encrypted(data_dir / login / "store.enc", store, password)
    if token:
        crypto.save_encrypted(data_dir / login / "dispatch.enc", {"token": token, "repo": repo}, password)
    return f"Account “{login}” created. Hand over the login name and initial password; they must change it at first login."


def delete_account(config_dir: Path, data_dir: Path, login: str) -> str:
    login = str(login or "").strip().lower()
    path = config_dir / f"{login}.yaml"
    if not USER_RE.match(login) or not path.exists():
        raise ValueError(f"Unknown login “{login}”.")
    if (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("primary"):
        raise ValueError("The admin account cannot be deleted.")
    path.unlink()
    shutil.rmtree(data_dir / login, ignore_errors=True)
    return f"Account “{login}” and all its data were deleted."


# ---------------------------------------------------------------- per-user secrets (encrypted with their password)
def files(user_dir: Path) -> dict[str, Path]:
    return {"tokens": user_dir / "garmin_tokens.enc", "keys": user_dir / "keys.enc", "mfa": user_dir / "garmin_mfa.enc",
            "dispatch": user_dir / "dispatch.enc"}


def load_keys(user_dir: Path, password: str | None) -> dict[str, Any]:
    if not password:
        return {}
    try:
        return crypto.load_encrypted(files(user_dir)["keys"], password, default={}) or {}
    except Exception:  # noqa: BLE001
        log.warning("Could not decrypt %s", files(user_dir)["keys"])
        return {}


def set_ai_key(user_dir: Path, password: str, key: Any) -> str:
    key = str(key or "").strip()
    keys = load_keys(user_dir, password)
    if key:
        if len(key) < 20 or len(key) > 200 or not re.fullmatch(r"[A-Za-z0-9_\-.]+", key):
            raise ValueError("That does not look like a Gemini API key.")
        keys["gemini"] = key
    else:
        keys.pop("gemini", None)
    path = files(user_dir)["keys"]
    if keys:
        crypto.save_encrypted(path, keys, password)
    elif path.exists():
        path.unlink()
    return "AI key saved – the next AI update uses it." if key else "AI key removed – advice is rule-based."


def change_password(user_dir: Path, old: str, new: str, store: dict[str, Any]) -> str:
    if err := check_password(new):
        raise ValueError(err)
    if new == old:
        raise ValueError("The new password must differ from the current one.")
    for path in files(user_dir).values():  # re-encrypt every secret file; the store is saved by the caller
        if path.exists():
            crypto.save_encrypted(path, crypto.load_encrypted(path, old), new)
    if autorun_file(user_dir).exists():
        save_autorun(user_dir, new)
    store.setdefault("account", {})["must_change"] = False
    return "Password changed."


def autorun_file(user_dir: Path) -> Path:
    return user_dir / "autorun.sealed"


def save_autorun(user_dir: Path, password: str) -> bool:
    """Opt-in daily run: keep the password sealed for the workflow (only SESSION_PRIVATE_KEY opens it).

    Rewritten only when the password differs. False when the workflow has no key (daily run impossible).
    """
    pem, path = os.getenv("SESSION_PRIVATE_KEY"), autorun_file(user_dir)
    if not pem:
        return False
    if load_autorun(user_dir) == password:
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(crypto.seal_json({"password": password}, crypto.public_key_b64(pem))), encoding="utf-8")
    return True


def load_autorun(user_dir: Path) -> str | None:
    pem, path = os.getenv("SESSION_PRIVATE_KEY"), autorun_file(user_dir)
    if not (pem and path.exists()):
        return None
    try:
        pw = (crypto.open_sealed(json.loads(path.read_text(encoding="utf-8")), pem) or {}).get("password")
    except Exception:  # noqa: BLE001 - e.g. the key was rotated
        return None
    if pw and os.getenv("GITHUB_ACTIONS"):
        print(f"::add-mask::{pw}")
    return pw or None


def remove_autorun(user_dir: Path) -> None:
    autorun_file(user_dir).unlink(missing_ok=True)


def refresh_dispatch(user_dir: Path, password: str, token: str | None, repo: str) -> None:
    """Keep the user's encrypted dispatch token current (e.g. after the admin rotated DISPATCH_TOKEN)."""
    if not (token and password):
        return
    path, want = files(user_dir)["dispatch"], {"token": token, "repo": repo}
    try:
        if crypto.load_encrypted(path, password) == want:
            return
    except Exception:  # noqa: BLE001 - unreadable: rewrite
        pass
    crypto.save_encrypted(path, want, password)


@contextlib.contextmanager
def ai_env(locked: bool, user_dir: Path, password: str | None) -> Iterator[None]:
    """Locked users never use the admin's AI keys - only their own Gemini key, if they added one."""
    if not locked:
        yield
        return
    saved = {k: os.environ.pop(k) for k in AI_ENV if k in os.environ}
    key = load_keys(user_dir, password).get("gemini")
    if key:
        os.environ.update(GEMINI_API_KEY=key, COACH_PROVIDER="gemini")
    try:
        yield
    finally:
        for k in AI_ENV:
            os.environ.pop(k, None)
        os.environ.update(saved)


# ---------------------------------------------------------------- Garmin sign-in from the dashboard
def _garmin_error(exc: BaseException) -> str:
    name, text = type(exc).__name__, str(exc).lower()
    if "toomany" in name.lower() or "429" in text:
        return "Garmin is limiting sign-ins right now. Wait an hour and try again."
    if "mfa" in text or "code" in text:
        return "Garmin did not accept the code. Request a new one by connecting again."
    if "auth" in name.lower() or "401" in text or "password" in text or "credential" in text:
        return "Garmin rejected the email or password."
    return f"Garmin sign-in failed ({name})."


def garmin_connect(user_dir: Path, password: str, email: Any, garmin_password: Any) -> dict[str, Any]:
    """Log in once; tokens (valid for months, refreshed by every sync) are kept, the Garmin password is not."""
    from garminconnect import Garmin

    from . import garmin

    email, garmin_password = str(email or "").strip(), str(garmin_password or "")
    if not email or not garmin_password:
        return {"status": "error", "message": "Enter your Garmin email and password.", "at": now_iso()}
    f = files(user_dir)
    try:
        client = Garmin(email, garmin_password, return_on_mfa=True)
        result, state = client.login()
        if result == "needs_mfa":
            crypto.save_encrypted(f["mfa"], {"state": state, "at": now_iso()}, password)
            return {"status": "needs_mfa", "message": "Garmin sent you a security code (email or app). Enter it to finish.", "at": now_iso()}
        crypto.save_encrypted(f["tokens"], garmin.export_tokens(client), password)
    except Exception as exc:  # noqa: BLE001
        log.warning("Garmin connect failed: %s", type(exc).__name__)
        return {"status": "error", "message": _garmin_error(exc), "at": now_iso()}
    return {"status": "ok", "message": "Garmin connected.", "name": _full_name(client), "at": now_iso()}


def garmin_mfa(user_dir: Path, password: str, code: Any) -> dict[str, Any]:
    from garminconnect import Garmin

    from . import garmin

    f, code = files(user_dir), re.sub(r"\s", "", str(code or ""))
    if not code:
        return {"status": "needs_mfa", "message": "Enter the security code from Garmin.", "at": now_iso()}
    try:
        state = crypto.load_encrypted(f["mfa"], password)
    except Exception:  # noqa: BLE001
        state = None
    if not state:
        return {"status": "error", "message": "The Garmin sign-in expired. Connect again.", "at": now_iso()}
    try:
        client = Garmin(return_on_mfa=True)
        client.resume_login(state["state"], code)
        crypto.save_encrypted(f["tokens"], garmin.export_tokens(client), password)
    except Exception as exc:  # noqa: BLE001
        log.warning("Garmin MFA failed: %s", type(exc).__name__)
        f["mfa"].unlink(missing_ok=True)
        return {"status": "error", "message": _garmin_error(exc) if "auth" not in type(exc).__name__.lower()
                else "Garmin did not accept the code. Connect again to get a new one.", "at": now_iso()}
    f["mfa"].unlink(missing_ok=True)
    return {"status": "ok", "message": "Garmin connected.", "name": _full_name(client), "at": now_iso()}


def _full_name(client) -> str | None:
    try:
        return client.get_full_name()
    except Exception:  # noqa: BLE001
        return None


def public_key_file(site_dir: Path) -> None:
    pem = os.getenv("SESSION_PRIVATE_KEY")
    if pem:
        (site_dir / "session-key.json").write_text(json.dumps({"spki": crypto.public_key_b64(pem)}), encoding="utf-8")
