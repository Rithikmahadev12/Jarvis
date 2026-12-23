"""Daily quota ledger and exhaustion latch for the gemini-live brain.

Two jobs, both small:

- count tokens per day and say when to warn (80%, 95%, empty)
- latch the provider off once Gemini has actually refused, so a hundred steps
  do not each pay a dead round trip before falling back

The day rolls at midnight Pacific, which is when the free tier resets. That
boundary is approximate: the constant is 08:00 UTC, so it drifts by an hour
under daylight saving. The reset *time* is reported to the user exactly as
computed, and every warning says it is an estimate. Only a 429 is exact.

State lives in one JSON file. `JARVIS_QUOTA_STATE` overrides the path so tests
and the bench do not touch the real ledger.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# Free tier resets at midnight Pacific = 08:00 UTC (off by an hour under DST).
RESET_UTC_HOUR = 8
WARN_FRACTION = 0.80
CRITICAL_FRACTION = 0.95
# Falling back to the default daily allowance when nothing says what it is.
DEFAULT_DAILY_TOKENS = 250_000


def state_path() -> Path:
    override = os.environ.get("JARVIS_QUOTA_STATE")
    if override:
        return Path(override)
    home = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    return home / "JarvisApp" / "quota_state.json"


def _now(now: float | None) -> datetime:
    return datetime.fromtimestamp(now if now is not None else time.time(), timezone.utc)


def day_key(now: float | None = None) -> str:
    """The Pacific quota day a moment belongs to."""
    return (_now(now) - timedelta(hours=RESET_UTC_HOUR)).strftime("%Y-%m-%d")


def next_reset(now: float | None = None) -> datetime:
    """The next midnight-Pacific instant, as UTC."""
    moment = _now(now)
    today = moment.replace(hour=RESET_UTC_HOUR, minute=0, second=0, microsecond=0)
    return today if moment < today else today + timedelta(days=1)


def reset_in_text(now: float | None = None) -> str:
    """'in 4h 12m' - what the alert tells him, rather than a clock time in UTC."""
    left = next_reset(now) - _now(now)
    minutes = max(1, int(left.total_seconds() // 60))
    hours, minutes = divmod(minutes, 60)
    return f"in {hours}h {minutes}m" if hours else f"in {minutes}m"


def load(now: float | None = None) -> dict[str, Any]:
    """Today's row. A row from a previous day reads as empty and unlatched."""
    try:
        data = json.loads(state_path().read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    today = day_key(now)
    if data.get("day") != today:
        data = {k: v for k, v in data.items() if k == "notified_day"}
        data["day"] = today
        data.setdefault("tokens", 0)
        data["latched"] = False
        data["latched_at"] = None
        data["reason"] = ""
    return data


def save(data: dict[str, Any]) -> None:
    path = state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    except OSError:
        pass  # a missing ledger must never fail a turn


def record(tokens: int, now: float | None = None, allowance: int | None = None) -> dict[str, Any]:
    """Add `tokens` to today's counter and report the warning level (0, 1 or 2)."""
    data = load(now)
    data["tokens"] = int(data.get("tokens") or 0) + max(0, int(tokens))
    cap = int(allowance or os.environ.get("JARVIS_QUOTA_DAILY") or DEFAULT_DAILY_TOKENS)
    fraction = (data["tokens"] / cap) if cap > 0 else 0.0
    level = 2 if fraction >= 1.0 else 1 if fraction >= CRITICAL_FRACTION else 1 if fraction >= WARN_FRACTION else 0
    if fraction >= CRITICAL_FRACTION:
        level = 2
    data["level"] = level
    data["allowance"] = cap
    data["reset_in"] = reset_in_text(now)
    save(data)
    return data


def get(now: float | None = None) -> dict[str, Any]:
    data = load(now)
    data.setdefault("tokens", 0)
    data["reset_in"] = reset_in_text(now)
    return data


def is_latched(now: float | None = None) -> bool:
    return bool(load(now).get("latched"))


def latch(reason: str, now: float | None = None) -> None:
    data = load(now)
    data["latched"] = True
    data["latched_at"] = _now(now).isoformat()
    data["reason"] = str(reason)[:200]
    data["notified_day"] = data.get("notified_day") if data.get("notified_day") == day_key(now) else None
    save(data)


def clear(reason: str = "retry", now: float | None = None) -> None:
    data = load(now)
    data["latched"] = False
    data["latched_at"] = None
    data["reason"] = ""
    data["cleared_by"] = reason
    save(data)


def take_notification(now: float | None = None) -> bool:
    """True once per day: the caller may send one message and no more."""
    data = load(now)
    today = day_key(now)
    if data.get("notified_day") == today:
        return False
    data["notified_day"] = today
    save(data)
    return True


def summary(now: float | None = None) -> str:
    """One line for /quota."""
    data = get(now)
    used = int(data.get("tokens") or 0)
    cap = int(data.get("allowance") or DEFAULT_DAILY_TOKENS)
    state = "exhausted, latched" if data.get("latched") else "usable"
    return (f"{used:,} / ~{cap:,} tokens today (estimate) - {state}. "
            f"Resets {data['reset_in']}. Live-tier numbers, so treat the count as approximate.")
