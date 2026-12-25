"""
jarvis_cat/notch_host.py — the Qt side of the notch.

The island is a Tk window, so it lives in its own process; this owns that
process and talks to it one line at a time. Tk and Qt each get their own main
loop and neither can deadlock the other.

The island reports what it is doing: it prints `peek`, `shown` or `hidden` on
its stdout each time it settles into a state, and a reader thread here believes
that rather than guessing from a stopwatch. A state line that never arrives is
retried once and then reported, so a spawn that silently dies cannot leave the
tray insisting the island is up.

Nothing here runs off Windows: the input polling and the colour key are Win32.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time

from . import notch

CREATE_NO_WINDOW = 0x08000000
ECHO_WAIT = 0.7          # how long to wait for the island to say where it is

PEEK = "peek"
SHOWN = "shown"
HIDDEN = "hidden"
_STATES = (PEEK, SHOWN, HIDDEN)


def parse_state(line: str) -> str | None:
    """One line off the island -> a state, or None for anything else it prints."""
    word = (line or "").strip().lower()
    return word if word in _STATES else None


class NotchHost:
    def __init__(self, root_dir: str | None = None) -> None:
        self.root_dir = root_dir or os.environ.get("JARVIS_ROOT") or os.getcwd()
        self.proc: subprocess.Popen | None = None
        self._state = HIDDEN
        self._lock = threading.Lock()
        self._echoed = 0             # state lines seen; a retry waits for this to move
        self._shown_until = 0.0      # safety net under the state, not the decision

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
                args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, bufsize=1, env=env,
                creationflags=CREATE_NO_WINDOW if self.supported else 0)
        except OSError as exc:
            print(f"  notch   : could not start ({type(exc).__name__}: {exc})")
            self.proc = None
            return False
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
        return True

    def _read(self, proc: subprocess.Popen) -> None:
        """Believe the island. It is the only thing that knows what is on screen."""
        stream = proc.stdout
        if stream is None:
            return
        try:
            for line in stream:
                state = parse_state(line)
                if state:
                    self._apply(state, proc)
        except (OSError, ValueError):
            pass

    def _apply(self, state: str, proc: subprocess.Popen | None = None) -> None:
        if proc is not None and proc is not self.proc:
            return
        with self._lock:
            self._state = state
            self._echoed += 1
        if state == HIDDEN:
            self._shown_until = 0.0
        else:
            cfg = notch.load_config(self.root_dir)["notch"]
            if cfg.get("autohide", True):
                hold = (int(cfg.get("peek_ms", 1800)) + int(cfg.get("autohide_ms", 6000))) / 1000.0
                self._shown_until = time.monotonic() + hold + 1.0
            else:
                self._shown_until = float("inf")

    def send(self, line: str) -> None:
        stdin = getattr(self.proc, "stdin", None) if self.proc is not None else None
        if not self._alive() or stdin is None:
            return
        try:
            stdin.write(line + "\n")
            stdin.flush()
        except (OSError, ValueError):
            self.proc = None

    def stop(self) -> None:
        self.send("quit")
        proc, self.proc = self.proc, None
        self._state = HIDDEN
        if proc is None:
            return
        try:
            proc.wait(timeout=1.5)
        except Exception:
            try:
                proc.terminate()
            except Exception:
                pass

    # --- truth -----------------------------------------------------------
    def visible(self) -> bool:
        with self._lock:
            state = self._state
        return self._alive() and state != HIDDEN and time.monotonic() < (self._shown_until or 0)

    def _expect(self, tries: int = 2) -> None:
        """Wait for the island to say where it is. One retry, then say so."""
        def wait() -> None:
            for attempt in range(tries):
                seen = self._echoed
                deadline = time.monotonic() + ECHO_WAIT
                while time.monotonic() < deadline:
                    if self._echoed != seen:
                        return
                    time.sleep(0.02)
                if attempt == 0:
                    print("  notch   : no answer, spawning it again")
                    self.stop()
                    if not self._spawn():
                        return
                    self.send("show")
                    self._apply(PEEK)
            print("  notch   : the island never reported, so it is not on screen")
            self._apply(HIDDEN)
        threading.Thread(target=wait, daemon=True).start()

    # --- controls --------------------------------------------------------
    def enabled(self) -> bool:
        return notch.is_enabled(self.root_dir)

    def menu_label(self) -> str:
        if not self.enabled():
            return "Turn the notch on"
        return "Hide the notch" if self.visible() else "Show the notch"

    def menu_action(self) -> bool:
        """Do what the label says, and never disarm: hiding is not switching off."""
        if not self.enabled():
            self.set_enabled(True)
            return True
        if self.visible():
            self.dismiss()
            return True
        self.wake()
        return True

    def wake(self) -> None:
        if not self.enabled():
            return
        if not self._spawn():
            return
        self.send("show")
        self._apply(PEEK)
        self._expect()

    def open(self) -> None:
        if self.enabled() and self._spawn():
            self.send("open")
            self._apply(SHOWN)

    def dismiss(self) -> None:
        self.send("hide")
        self._apply(HIDDEN)

    def set_enabled(self, on: bool) -> bool:
        on = notch.set_enabled(on, self.root_dir)
        if on:
            self.wake()
        else:
            self.send("hide")
            self._apply(HIDDEN)
        return on

    def toggle(self) -> bool:
        return self.set_enabled(not self.enabled())
