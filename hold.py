"""Hold mode: you can take the machine at any moment, silently.

The rule is one-way and instant -- the human moves the mouse or types, Jarvis
suspends without asking, and stays out until 60 s of quiet. What it must never do
is trip on its own synthetic input, which is what the 400 ms lockout is for: any
event inside that window is attributable to Jarvis and ignored.

Release order is deliberate. Tray first (fastest, no cursor), then voice, then the
WhatsApp feed. Nothing here prompts, because a prompt steals focus.
"""

from __future__ import annotations

import os
import threading
import time

LOCKOUT_S = 0.4
IDLE_RESUME_S = 60.0
POLL_S = 0.05

WINDOWS = os.name == "nt"


class Hold:
    def __init__(self, profile, engine, source=None):
        self.profile = profile
        self.engine = engine
        self.source = source
        self.held = False
        self.reason = ""
        self.synthetic_at = 0.0
        self.last_event_at = 0.0
        self.holds = 0
        self.trips = 0
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = None
        self._resume_hooks = []

    # ---------------------------------------------------------------- state

    @property
    def enabled(self) -> bool:
        return (self.profile.get("hold") or {}).get("enabled", True)

    def note_synthetic(self):
        """Called by anything that injects input, immediately before injecting."""
        self.synthetic_at = time.time()

    def observe(self, kind: str = "move", when: float | None = None) -> str | None:
        """Feed one real input event. Returns 'held' / 'resumed' when it flips."""
        when = when or time.time()
        with self._lock:
            if not self.enabled:
                return None
            if when - self.synthetic_at < LOCKOUT_S:
                return None  # Jarvis did this, not the human
            self.last_event_at = when
            if not self.held:
                self.held = True
                self.holds += 1
                self.reason = "you took the mouse" if kind == "move" else "you started typing"
                self._set_engine_state("held")
                if self.engine:
                    self.engine.log(f"held -- {self.reason}")
                return "held"
            return None

    def release(self, why="released") -> None:
        with self._lock:
            if not self.held:
                return
            self.held = False
            self.last_event_at = 0.0
            if self.engine:
                self.engine.log(f"resumed -- {why}")
            self._set_engine_state("running")
        for hook in self._resume_hooks:
            try:
                hook()
            except Exception:  # noqa: BLE001
                pass

    def on_resume(self, fn):
        self._resume_hooks.append(fn)
        return fn

    def _set_engine_state(self, value):
        if not self.engine:
            return
        try:
            if self.engine.state.get("state") in ("running", "held"):
                self.engine.state["state"] = value
                self.engine.state["hold_reason"] = self.reason
                self.engine.save()
        except Exception:  # noqa: BLE001
            pass

    # -------------------------------------------------------------- blocking

    def wait_if_held(self, reason: str = "step", timeout: float | None = None) -> bool:
        """Block a cursor-needing step instead of clicking over the human."""
        if not self.held:
            return False
        started = time.time()
        if self.engine:
            self.engine.log(f"{reason}: waiting for you")
        while self.held:
            if timeout and (time.time() - started) > timeout:
                return True
            time.sleep(POLL_S * 4)
        return True

    def tick(self, now: float | None = None) -> None:
        """Idle clock: resume alone after IDLE_RESUME_S of quiet."""
        now = now or time.time()
        with self._lock:
            if self.held and self.last_event_at and (now - self.last_event_at) >= IDLE_RESUME_S:
                self.release(f"{IDLE_RESUME_S:.0f}s idle")

    # ---------------------------------------------------------------- source

    def attach(self):
        if not self.enabled or self.source is not None or self._thread:
            return
        if WINDOWS:
            self.source = WinPollSource()
        else:
            return  # headless: tests drive observe() directly
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="hold-watch", daemon=True)
        self._thread.start()

    def detach(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
            self._thread = None

    def _loop(self):
        while not self._stop.is_set():
            moved, keyed = self.source.poll()
            if moved or keyed:
                self.observe("move" if moved else "key")
            self.tick()
            self._stop.wait(POLL_S)


class WinPollSource:
    """Real cursor/keystroke detection without a hook that the game can swallow."""

    def __init__(self):
        self._last = None
        self._keys = None

    def poll(self):
        import ctypes
        from ctypes import wintypes

        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        pt = POINT()
        if not ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            return (False, False)
        pos = (pt.x, pt.y)
        moved = self._last is not None and pos != self._last
        self._last = pos

        # Any key held down counts as typing.
        keyed = False
        for vk in range(0x08, 0xFF):
            if ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000:
                keyed = True
                break
        return (moved, keyed)


def tray_toggle(hold: Hold):
    """Tray entry point: one click flips, whichever way is useful."""

    def _fn(*_a, **_k):
        if hold.held:
            hold.release("tray toggle")
        else:
            hold.observe("move")
            hold.last_event_at = time.time()

    return _fn


def voice_hook(hold: Hold, utterance: str) -> bool:
    """`keep going` / `hold` from the existing voice loop. True when handled."""
    text = (utterance or "").strip().lower()
    if text in ("keep going", "resume", "carry on", "go on"):
        hold.release("voice")
        return True
    if text in ("hold", "hold on", "stop", "pause", "wait"):
        if not hold.held:
            hold.observe("move")
            hold.last_event_at = time.time()
        return True
    return False
