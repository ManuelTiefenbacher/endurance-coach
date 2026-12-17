"""Daily run times: every user can pick a time for a full Garmin sync + AI coach run (dashboard settings).

data/schedule.json holds only times and dates, no health data:
    {"<login>": {"daily_run": "06:00", "timezone": "Europe/Vienna", "last_run": "2026-12-16", "push_pending": true}}

push_pending: sealed push messages wait in data/<login>/push_queue.sealed; they are sent between PUSH_FROM and
PUSH_UNTIL local time (no notifications at night), so the hourly check also starts a run for them.

The workflow checks it hourly (`python -m coach.schedule` writes due=true/false to $GITHUB_OUTPUT) and only then
starts the real pipeline with --scheduled. GitHub schedules can be late, so a run counts as due for WINDOW after
its time, once per day. Standard library only, so the check needs no pip install.
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone as tzone
from pathlib import Path
from typing import Iterable
from zoneinfo import ZoneInfo

DEFAULT_FILE = Path(__file__).resolve().parent.parent / "data" / "schedule.json"
WINDOW = timedelta(hours=4)
PUSH_FROM, PUSH_UNTIL = (7, 0), (21, 30)
_HHMM = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def parse_time(value) -> str | None:
    """'6:00' / '06:00' -> '06:00'; anything else (empty, invalid) -> None (= off)."""
    m = _HHMM.match(str(value or "").strip())
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else None


def load(path: Path = DEFAULT_FILE) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(path: Path, data: dict) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def _set(path: Path, user: str, change: dict) -> None:
    """Apply `change` to the user's entry (None values remove keys; an empty entry is removed); save only on change."""
    data = load(path)
    entry = dict(data.get(user) or {})
    new = {k: v for k, v in {**entry, **change}.items() if v is not None}
    if set(new) <= {"timezone"}:
        new = {}
    if new == entry:
        return
    if new:
        data[user] = new
    else:
        data.pop(user, None)
    _save(path, data)


def update(path: Path, user: str, daily_run, tz: str | None) -> None:
    """Set or (daily_run empty) remove a user's daily run time; writes the file only when something changed."""
    run_at = parse_time(daily_run)
    _set(path, user, {"daily_run": run_at, "timezone": tz or "Europe/Vienna",
                      **({} if run_at else {"last_run": None})})


def set_push_pending(path: Path, user: str, pending: bool, tz: str | None = None) -> None:
    _set(path, user, {"push_pending": True if pending else None, **({"timezone": tz} if tz else {})})


def push_window(local: datetime) -> bool:
    return PUSH_FROM <= (local.hour, local.minute) < PUSH_UNTIL


def push_due(path: Path = DEFAULT_FILE, now: datetime | None = None) -> list[str]:
    """Users with waiting push messages whose local time is inside the notification window."""
    now, out = now or datetime.now(tzone.utc), []
    for user, entry in load(path).items():
        if not (entry or {}).get("push_pending"):
            continue
        try:
            local = now.astimezone(ZoneInfo(entry.get("timezone") or "Europe/Vienna"))
        except Exception:  # noqa: BLE001
            continue
        if push_window(local):
            out.append(user)
    return out


def mark(path: Path, user: str, day: str) -> None:
    data = load(path)
    if user in data:
        data[user]["last_run"] = day
        _save(path, data)


def due(path: Path = DEFAULT_FILE, users: Iterable[str] | None = None, now: datetime | None = None) -> dict[str, str]:
    """{login: local date of the due run} for users whose daily run time passed less than WINDOW ago."""
    now, wanted, out = now or datetime.now(tzone.utc), set(users) if users is not None else None, {}
    for user, entry in load(path).items():
        run_at = parse_time((entry or {}).get("daily_run"))
        if not run_at or (wanted is not None and user not in wanted):
            continue
        try:
            local = now.astimezone(ZoneInfo(entry.get("timezone") or "Europe/Vienna"))
        except Exception:  # noqa: BLE001 - unknown time zone
            continue
        h, m = map(int, run_at.split(":"))
        for back in (0, 1):  # yesterday's late-evening run may still be due after midnight
            start = (local - timedelta(days=back)).replace(hour=h, minute=m, second=0, microsecond=0)
            if start <= local < start + WINDOW and entry.get("last_run") != start.date().isoformat():
                out[user] = start.date().isoformat()
                break
    return out


def main() -> int:
    found, push = due(), push_due()
    print(f"Daily runs due: {', '.join(found) or 'none'} · push messages waiting: {', '.join(push) or 'none'}")
    if out := os.getenv("GITHUB_OUTPUT"):
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"due={'true' if found or push else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
