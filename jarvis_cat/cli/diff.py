"""Unified diffs, so a write is seen before it lands."""

from __future__ import annotations

import difflib

MAX_LINES = 220


def unified(old: str, new: str, name: str, context: int = 3) -> str:
    """A git-style diff with line numbers, or '' when nothing changes."""
    a = old.splitlines(keepends=True)
    b = new.splitlines(keepends=True)
    if old == new:
        return ""
    out = list(difflib.unified_diff(a, b, fromfile=f"a/{name}", tofile=f"b/{name}", n=context))
    if not out:
        # a change with no newline at the end still deserves a view
        out = [f"--- a/{name}\n", f"+++ b/{name}\n", "@@ file rewrites \n", f"-{old!r}\n", f"+{new!r}\n"]
    shown = out[:MAX_LINES]
    text = "".join(shown)
    if len(out) > MAX_LINES:
        text += f"... {len(out) - MAX_LINES} more diff lines\n"
    return text


def counts(old: str, new: str) -> tuple[int, int]:
    add = rem = 0
    for line in difflib.unified_diff(old.splitlines(), new.splitlines(), n=0):
        if line.startswith("+") and not line.startswith("+++"):
            add += 1
        elif line.startswith("-") and not line.startswith("---"):
            rem += 1
    return add, rem
