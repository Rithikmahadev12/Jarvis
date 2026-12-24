"""
jarvis_cat/notch_host.py — the Qt side of the notch.

The island is a Tk window, so it lives in its own process; this just owns that
process and talks to it one line at a time. Tk and Qt each get their own main
loop and neither can deadlock the other.

Nothing here runs on a platform that is not Windows: the input polling and the
colour key are both Win32.
"""

from __future__ import annotations

import os
import subprocess
import sys

from . import notch

CREATE_NO_WINDOW = 0x08000000


class NotchHost:
    def __init__(self, root_dir: str | None = None) -> None:
        self.root_dir = root_dir or os.environ.get("JARVIS_ROOT") or os.getcwd()
        self.proc: subprocess.Popen | None = None

    @property
    def supported(self) -> bool:
        return sys.platform.startswith("win")

    # --- process ---------------------------------------------------------
    def _alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _spawn(self) -> bool:
        if not self.supported:
            return False
        if self._alive():
            return True
        if getattr(sys, "frozen", False):
            args = [sys.executable, "--notch-child"]
        else:
            args = [sys.executable, "-m", "jarvis_cat.notch"]
        env = {**os.environ, "JARVIS_ROOT": self.root_dir}
        try:
            self.proc = subprocess.Popen(
                args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                text=True, env=env, creationflags=CREATE_NO_WINDOW if self.supported else 0)
        except OSError as exc:
            print(f"  notch   : could not start ({type(exc).__name__}: {exc})")
            self.proc = None
            return False
        return True

    def send(self, line: str) -> None:
        if not self._alive() or self.proc is None or self.proc.stdin is None:
            return
        try:
            self.proc.stdin.write(line + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError):
            self.proc = None

    def stop(self) -> None:
        self.send("quit")
        proc, self.proc = self.proc, None
        if proc is None:
            return
        try:
            proc.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            proc.terminate()

    # --- controls --------------------------------------------------------
    def enabled(self) -> bool:
        return notch.is_enabled(self.root_dir)

    def wake(self) -> None:
        if not self.enabled():
            return
        if self._spawn():
            self.send("show")

    def open(self) -> None:
        if self.enabled() and self._spawn():
            self.send("open")

    def dismiss(self) -> None:
        self.send("hide")

    def set_enabled(self, on: bool) -> bool:
        on = notch.set_enabled(on, self.root_dir)
        if on:
            self.wake()
        else:
            self.dismiss()
        return on

    def toggle(self) -> bool:
        return self.set_enabled(not self.enabled())
