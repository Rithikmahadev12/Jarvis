"""Builds handed to the server. The cat only remembers which finished jobs it has already told you about."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

from . import config

FINISHED = ("done", "failed", "interrupted")


def seen_path() -> Path:
    return config.LOG_DIR / "seen_jobs.json"


def load_seen() -> set:
    try:
        return set(json.loads(seen_path().read_text("utf-8")))
    except Exception:
        return set()


def save_seen(ids: Iterable[str]) -> None:
    try:
        seen_path().parent.mkdir(parents=True, exist_ok=True)
        seen_path().write_text(json.dumps(sorted(set(ids))[-100:]), "utf-8")
    except OSError:
        pass


def unseen_finished(jobs: list, seen: set) -> list:
    return [j for j in jobs or [] if isinstance(j, dict) and j.get("status") in FINISHED and j.get("id") not in seen]


def report(jobs: list, title: str) -> tuple[str, str]:
    """(card body, spoken line) for jobs that finished while the cat was closed or away."""
    lines, spoken = [], []
    for j in jobs:
        name = str(j.get("title") or "your idea")
        summary = str(j.get("summary") or "").strip()
        if j.get("status") == "done":
            lines.append(f"{name}: Jarvis finished its turn.\n{summary}")
            spoken.append(f"{name}: Jarvis finished its turn.")
        elif j.get("status") == "interrupted":
            lines.append(f"{name}: stopped early.\n{summary}")
            spoken.append(f"{name} stopped early because the server restarted.")
        else:
            lines.append(f"{name}: it failed.\n{summary}")
            spoken.append(f"{name} failed.")
    body = "\n\n".join(lines)
    return body, f"{title}, " + " ".join(spoken)[:400]
