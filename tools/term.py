"""Run a shell command and stream it to the log.

PowerShell safety rule from the human: a multi-line paste through `if/else`
breaks, so anything spawned here is one line, joined, and never a heredoc.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import dataclass


@dataclass
class Run:
    ok: bool
    code: int
    output: str


def shell() -> list[str]:
    if sys.platform.startswith("win"):
        exe = shutil.which("powershell") or shutil.which("pwsh")
        if exe:
            return [exe, "-NoProfile", "-NonInteractive", "-Command"]
        return ["cmd", "/c"]
    return ["/bin/sh", "-c"]


def one_line(cmd: str) -> str:
    return " ".join(part.strip() for part in cmd.strip().splitlines() if part.strip())


def run(cmd: str, cwd=None, log=None, timeout: int = 300) -> Run:
    line = one_line(cmd)
    proc = subprocess.run(
        shell() + [line],
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        timeout=timeout,
        encoding="utf-8",
        errors="replace",
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    if log:
        for chunk in out.splitlines()[-40:]:
            log("  | " + chunk)
    return Run(proc.returncode == 0, proc.returncode, out)
