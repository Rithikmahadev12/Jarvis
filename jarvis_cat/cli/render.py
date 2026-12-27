"""Terminal output: colours when the terminal wants them, plain text when it does not.

Nothing here touches the UI thread of the app; the CLI is its own process.
"""

from __future__ import annotations

import os
import sys

_COLOUR = os.environ.get("NO_COLOR") is None and (sys.stdout.isatty() or os.environ.get("CLICOLOR_FORCE"))


def _c(code: str, text: str) -> str:
    return f"\x1b[{code}m{text}\x1b[0m" if _COLOUR else text


def dim(t: str) -> str:
    return _c("2", t)


def bold(t: str) -> str:
    return _c("1", t)


def red(t: str) -> str:
    return _c("31", t)


def green(t: str) -> str:
    return _c("32", t)


def yellow(t: str) -> str:
    return _c("33", t)


def blue(t: str) -> str:
    return _c("36", t)


def out(text: str = "") -> None:
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


def step(tool: str, detail: str) -> None:
    out(dim("· ") + bold(tool) + (" " + dim(detail) if detail else ""))


def diff_block(text: str) -> None:
    for line in text.splitlines():
        if line.startswith("+++") or line.startswith("---"):
            out(blue(line))
        elif line.startswith("@@"):
            out(dim(line))
        elif line.startswith("+"):
            out(green(line))
        elif line.startswith("-"):
            out(red(line))
        else:
            out(dim(line))


def ask_line(question: str, reason: str) -> None:
    out("")
    out(yellow("allow?") + " " + question)
    if reason:
        out(dim("  (" + reason + ")"))
    out(dim("  /allow or /deny  ·  also on the notch and WhatsApp  ·  60s then deny"))
