"""How the camera effects are reached: voice, tray and Esc.

The controller talks to this and nothing else. Speech that reads as a rule is armed
here; the mic blocks go to the snap detector; Esc or a "stop the snap thing" clears
everything. No Qt import, so the tests can run it with no GUI.
"""

from __future__ import annotations

import time
from typing import Callable, Optional

from . import camfx_triggers as triggers
from .camfx import CamFX
from .snap import SnapSignal

NO_RULE = (
    "say it as a rule: if i snap, put the iron man suit on me, for one minute",
    "i missed the trigger. try: when i draw a box, make it the bahamas",
)

LANDMARK_WRIST = 15          # MediaPipe left wrist; the gate only needs one hand point


class CamFXService:
    """Owns the engine and the rule book. One instance per Jarvis run."""

    def __init__(self, cfg: Optional[dict] = None, engine: Optional[CamFX] = None,
                 on_change: Optional[Callable] = None) -> None:
        self.cfg = cfg or {}
        self.engine = engine or CamFX(cfg=self.cfg)
        self.signal = SnapSignal()
        self.on_change = on_change            # called with a status line when the rules change
        self.started = False

    # -- lifecycle ------------------------------------------------------
    def start(self) -> tuple:
        if self.started:
            return True, "camera effects are already running"
        ok, why = self.engine.start()
        if ok:
            self.started = True
            self.engine.on_box = self.on_box
            return True, f"camera effects on, publishing to the virtual camera ({why})"
        return False, f"camera effects could not start: {why}"

    def stop(self) -> None:
        self.engine.stop()
        self.started = False
        self.signal.reset()

    # -- voice ----------------------------------------------------------
    def ingest(self, text: str) -> tuple:
        """(handled, sentence). handled is False when the sentence is not about the camera."""
        clean = " ".join((text or "").split())
        if not clean:
            return False, ""
        if triggers.is_stop(clean):
            return True, self.cancel()
        rule = triggers.parse_rule(clean)
        if rule is None:
            if clean.lower().startswith(("if i ", "when i ", "whenever i ")):
                return False, NO_RULE[0] if "snap" in clean.lower() else NO_RULE[1]
            return False, ""
        if not self.started:
            ok, why = self.start()
            if not ok:
                return True, why
        self.engine.store.arm(rule)
        self._changed()
        unit = "minute" if rule.seconds >= 60 else "second"
        span = rule.seconds / 60.0 if rule.seconds >= 60 else rule.seconds
        return True, (f"armed: {rule.describe()}, for {int(span)} {unit}{'s' if span != 1 else ''}. "
                      f"it goes off on its own after that.")

    def cancel(self, reason: str = "cancelled") -> str:
        had = bool(self.engine.store.live())
        self.engine.store.clear()
        self.engine.set_box(None)
        self.signal.reset()
        self._changed()
        return "camera effects cleared" if had or reason != "cancelled" else "nothing was armed"

    def escape(self) -> str:
        """Esc in the app: drop every rule and finish the effect that is playing."""
        return self.cancel("escape")

    ## -- signals -------------------------------------------------------
    def on_snap(self, snap=None) -> Optional[object]:
        rule = self.engine.fire("snap", confidence=getattr(snap, "confidence", 0.9))
        if rule:
            self._changed()
        return rule

    def on_box(self, box) -> Optional[object]:
        self.engine.set_box(tuple(box) if box else None)
        rule = self.engine.fire("box")
        if rule:
            self._changed()
        return rule

    def feed_audio(self, block, hand: Optional[tuple] = None, now: Optional[float] = None) -> Optional[object]:
        """One 10 ms mic block. Comes back with a rule when a real snap landed."""
        if not self.started:
            return None
        now = time.monotonic() if now is None else now
        if hand is not None:
            self.engine.set_hand(hand)
        snap = self.signal.feed(block, hand, now)
        return self.on_snap(snap) if snap else None

    def feed_landmarks(self, points: dict) -> None:
        self.engine.set_landmarks(points or {})

    # -- readback -------------------------------------------------------
    def status(self, now: Optional[float] = None) -> str:
        if not self.started:
            return "camera effects are off"
        return self.engine.status()

    def tray_label(self) -> str:
        return "Camera effects: " + ("armed" if self.engine.store.live() else "off")

    def _changed(self) -> None:
        if self.on_change:
            try:
                self.on_change(self.status())
            except Exception:
                pass


class AudioTap:
    """Splits mic blocks: the clap listener keeps working, camfx gets a copy.

    Wrap the callback the app already passes to the mic reader; tie() hands back a
    drop-in replacement, so nothing else in the audio path changes.
    """

    def __init__(self, service: CamFXService) -> None:
        self.service = service
        self.hand: Optional[tuple] = None
        self.enabled = True

    def tie(self, callback: Callable) -> Callable:
        def wrapped(block, *args, **kwargs):
            if self.enabled:
                try:
                    self.service.feed_audio(block, self.hand)
                except Exception:
                    pass
            return callback(block, *args, **kwargs)
        return wrapped
