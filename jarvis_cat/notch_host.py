"""
jarvis_cat/notch_host.py — which island shows, and the Tk one's process.

Two backends, one interface:

  openpixel  OpenPixel is installed, so its island is the notch. This pushes
              states to its loopback API (jarvis_cat/openpixel.py). Nothing is
              spawned here except the exe itself, if it is installed and shut.
  tk         the built-in Tk island (jarvis_cat/notch.py) in its own process.
              Tk and Qt each get their own main loop and can deadlock, so it
              never runs in-process; this owns that process and talks to it one
              line at a time, and the island prints `peek`, `shown` or `hidden`
              as it settles so this believes it rather than guessing.

The backend is chosen once per wake: JARVIS_NOTCH_BACKEND, else notch.backend
in the settings, else openpixel. If OpenPixel is absent or its port stops
answering, wake() degrades to the Tk island for the rest of the session instead
of leaving no notch at all. jarvis_cat/notch.py and notch_cards.py are still
shipped for exactly that.

Nothing here runs off Windows: the input polling and the colour key are Win32.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time

from . import notch
from . import openpixel

CREATE_NO_WINDOW = 0x08000000
ECHO_WAIT = 0.7          # how long to wait for the island to say where it is
BACKEND_ENV = "JARVIS_NOTCH_BACKEND"

PEEK = "peek"
SHOWN = "shown"
HIDDEN = "hidden"
_STATES = (PEEK, SHOWN, HIDDEN)


def parse_state(line: str) -> str | None:
    """One line off the island -> a state, or None for anything else it prints."""
    word = (line or "").strip().lower()
    return word if word in _STATES else None


def _settings(root_dir: str) -> dict:
    try:
        return notch.load_config(root_dir)["notch"]
    except Exception:
        return {}


class NotchHost:
    def __init__(self, root_dir: str | None = None) -> None:
        self.root_dir = root_dir or os.environ.get("JARVIS_ROOT") or os.getcwd()
        self.proc: subprocess.Popen | None = None
        self._state = HIDDEN
        self._lock = threading.Lock()
        self._echoed = 0             # state lines seen; a retry waits for this to move
        self._shown_until = 0.0      # safety net under the state, not the decision
        self._backend = ""           # "" until something happens, then "openpixel" or "tk"
        self._bridge: openpixel.Bridge | None = None
        self._built_tried = False

    @property
    def supported(self) -> bool:
        return sys.platform.startswith("win")

    # --- choosing the island ---------------------------------------------
    def _pref(self) -> str:
        want = (os.environ.get(BACKEND_ENV) or _settings(self.root_dir).get("backend") or "openpixel")
        return "tk" if str(want).strip().lower() in ("tk", "builtin", "fallback") else "openpixel"

    def _ensure_bridge(self) -> openpixel.Bridge:
        if self._bridge is None:
            cfg = _settings(self.root_dir).get("openpixel") or {}
            self._bridge = openpixel.Bridge(port=cfg.get("port") or openpixel.DEFAULT_PORT,
                                            exe=str(cfg.get("path") or ""), root_dir=self.root_dir)
        return self._bridge

    def _resolve(self) -> str:
        """The backend for this session. A degraded one stays degraded."""
        if self._backend == "tk" and self._pref() != "tk" and self._bridge is not None and self._bridge.reachable():
            self._retire_tk()                     # the island came up late: only one notch
        if self._backend:
            return self._backend
        if self._pref() == "tk":
            self._backend = "tk"
            return "tk"
        if not self.supported:
            self._degrade("no Windows here")
            return "tk"
        bridge = self._ensure_bridge()
        if bridge.available():
            self._backend = "openpixel"
            return "openpixel"
        if not self._built_tried:                 # build behind the Tk island, never in front of it
            self._built_tried = True
            threading.Thread(target=self._build_soon, args=(bridge,), daemon=True).start()
        self._degrade(bridge.last_error or "OpenPixel is not installed")
        return "tk"

    def _degrade(self, reason: str) -> None:
        if self._backend != "tk":
            print(f"  notch   : OpenPixel unavailable ({reason}); using the built-in island")
        self._backend = "tk"

    def _retire_tk(self) -> None:
        """Close the built-in island and hand over to JarvisPixel."""
        self.send("quit")
        self.proc = None
        self._backend = "openpixel"

    def _watch_for_island(self, proc) -> None:
        while proc is self.proc and proc.poll() is None:
            time.sleep(2.0)
            if self._pref() != "tk" and self._bridge is not None and self._bridge.reachable():
                if proc is self.proc:
                    self._retire_tk()
                return

    def _build_soon(self, bridge) -> None:
        """A first publish takes minutes. The Tk island shows while it runs, then
        the next wake picks the real one instead of the app hanging on a build."""
        if bridge.ensure_built():
            print("  notch   : OpenPixel is built; the next wake uses it")
            if self._backend == "tk":
                self._backend = ""

    def _bridge_up(self) -> bool:
        return bool(self._backend == "openpixel" and self._bridge is not None and self._bridge.reachable())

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
        threading.Thread(target=self._watch_for_island, args=(self.proc,), daemon=True).start()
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
            cfg = _settings(self.root_dir)
            if cfg.get("autohide", True):
                hold = (int(cfg.get("peek_ms", 1800)) + int(cfg.get("autohide_ms", 6000))) / 1000.0
                self._shown_until = time.monotonic() + hold + 1.0
            else:
                self._shown_until = float("inf")

    def send(self, line: str) -> None:
        """One command to the Tk island. The openpixel backend has its own verbs."""
        stdin = getattr(self.proc, "stdin", None) if self.proc is not None else None
        if not self._alive() or stdin is None:
            return
        try:
            stdin.write(line + "\n")
            stdin.flush()
        except (OSError, ValueError):
            self.proc = None

    def stop(self) -> None:
        if self._backend == "openpixel" and self._bridge is not None:
            self._bridge.shutdown()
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

    # --- truth ------------------------------------------------------------
    def visible(self) -> bool:
        with self._lock:
            state = self._state
        if state == HIDDEN or time.monotonic() >= (self._shown_until or 0):
            return False
        return self._alive() or self._bridge_up()

    def _expect(self, tries: int = 2) -> None:
        """Wait for the island to say where it is. One retry, then say so."""
        if self._backend == "openpixel":
            return                   # a reachable loopback port is the answer; nothing to retry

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

    # --- controls ---------------------------------------------------------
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
        if self._resolve() == "openpixel":
            bridge = self._bridge
            if bridge is not None and bridge.ensure_running():
                note = str(_settings(self.root_dir).get("peek_note") or "")
                if bridge.wake(note):
                    self._apply(PEEK)
                    return
            self._degrade(bridge.last_error if bridge is not None else "no bridge")
        if not self._spawn():
            return
        self.send("show")
        self._apply(PEEK)
        self._expect()

    def open(self) -> None:
        if not self.enabled():
            return
        if self._resolve() == "openpixel":
            bridge = self._bridge
            if bridge is not None and bridge.ensure_running() and bridge.open():
                self._apply(SHOWN)
                return
            self._degrade(bridge.last_error if bridge is not None else "no bridge")
        if self._spawn():
            self.send("open")
            self._apply(SHOWN)

    def dismiss(self) -> None:
        """Drop it. OpenPixel has no hide on its loopback, so this is Jarvis-local:
        the island auto-hides itself and the tray stops calling it up."""
        if self._backend == "openpixel" and self._bridge is not None:
            self._bridge.dismiss()
        self.send("hide")
        self._apply(HIDDEN)

    def set_enabled(self, on: bool) -> bool:
        on = notch.set_enabled(on, self.root_dir)
        if on:
            self.wake()
        else:
            self.dismiss()
        return on

    def toggle(self) -> bool:
        return self.set_enabled(not self.enabled())

    # --- content, for openpixel -------------------------------------------
    def card(self, title: str, text: str = "") -> bool:
        """A card on the island. False when the Tk island is the one showing."""
        if self._resolve() != "openpixel" or self._bridge is None:
            return False
        return self._bridge.card(title, text)

    def counter(self, name: str, value, sub: str = "") -> bool:
        """A live tile: a counter, a stat, a status line."""
        if self._resolve() != "openpixel" or self._bridge is None:
            return False
        return self._bridge.tile(name, name.replace("_", " ").title(), value, sub)

    def progress(self, name: str, status: str, step: str = "", percent: int | None = None) -> bool:
        """A long task on its agent row."""
        if self._resolve() != "openpixel" or self._bridge is None:
            return False
        return self._bridge.agent(name, status, step, percent)
