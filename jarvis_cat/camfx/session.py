"""Mode state: off, arming, ready, preview, live, running.

Triggers spend uses and a use starts one run. A run ends by itself at the spec's
duration plus its hold; the last use ends the mode with it. "stop camera effects"
drops everything at once and hands the plain camera back.

The session owns no threads and no UI: frame ticks, snaps, voice and the notch's
go-live / discard drive it, which keeps it testable.
"""

from __future__ import annotations

import time
from pathlib import Path

from . import schema

OFF, ARMING, READY, PREVIEW, LIVE, RUNNING = "off", "arming", "ready", "preview", "live", "running"
UNLIMITED = 0
DEFAULT_EFFECT = "endgame_snap"          # what a bare snap falls back to


class Session:
    def __init__(self, engine, root: Path, on_state=None, speak=None, play_sound=None, clock=time.monotonic):
        self.engine = engine
        self.root = Path(root)
        self.on_state = on_state or (lambda *a, **k: None)
        self.speak = speak or (lambda *a, **k: None)
        self.play_sound = play_sound or (lambda *a, **k: None)
        self.clock = clock
        self.state = OFF
        self.budget = 1
        self.used = 0
        self.current: schema.EffectSpec | None = None
        self.started = False
        self._run_until = 0.0
        self._hold_until = 0.0
        self._previewing: schema.EffectSpec | None = None
        self.problems: list = []

    # ── effects on disk ───────────────────────────────────────────────────────

    def catalog(self) -> list:
        """[(name, title)] for the effects that load."""
        found = []
        base = self.root / "effects"
        if not base.is_dir():
            return found
        for folder in sorted(base.iterdir()):
            if not folder.is_dir() or folder.name.startswith(("_", ".")):
                continue
            try:
                spec = schema.load(folder)
            except schema.SpecError:
                continue
            found.append((spec.name, spec.title))
        return found

    def load_effect(self, name: str) -> schema.EffectSpec | None:
        key = (name or "").strip().lower().replace(" ", "_")
        direct = self.root / "effects" / key
        if direct.is_dir():
            try:
                return schema.load(direct)
            except schema.SpecError as exc:
                self.problems.append(str(exc))
                return None
        for name_key, title in self.catalog():                     # then by spoken title
            if key and (key in name_key.lower() or key in title.lower()):
                try:
                    return schema.load(self.root / "effects" / name_key)
                except schema.SpecError:
                    return None
        return None

    # ── state ─────────────────────────────────────────────────────────────────

    def _set(self, state: str, **info) -> None:
        self.state = state
        self.on_state(state, **info)

    def start(self, effect: str | None = None, uses: int | None = None) -> bool:
        spec = None
        if effect:
            spec = self.load_effect(effect)
            if spec is None:
                self.speak(f"I don't have an effect called {effect}.")
                return False
        if not getattr(self.engine.sink, "ok", False):
            self.speak("The virtual camera isn't running.")
            return False
        if spec is not None:                 # re-arming with no name keeps the last effect
            self.current = spec
        self.budget = uses if uses and uses > 0 else 1
        self.used = 0
        self.engine.capture_plate()
        self._set(ARMING, effect=spec.name if spec else None)
        return True

    def armed(self) -> None:
        if self.state != ARMING:
            return
        self.engine.route = "live"
        self._set(READY, budget=self.budget, effect=self.current.name if self.current else None)
        self.speak("Effects camera on. Pick an effect, or just snap.")

    def set_budget(self, uses: int) -> None:
        self.budget = max(1, int(uses))
        self.used = 0
        if self.state in (READY, LIVE, RUNNING):
            self._set(self.state, budget=self.budget)

    # ── preview gate ──────────────────────────────────────────────────────────

    def preview(self, spec) -> bool:
        if self.state not in (READY, LIVE, RUNNING):
            self.speak("Start the effects camera first.")
            return False
        self._previewing = spec
        self.engine.route = "preview"
        self.engine.load(spec)
        self._set(PREVIEW, effect=spec.name, title=spec.title)
        return True

    def go_live(self) -> bool:
        if self.state != PREVIEW or self._previewing is None:
            return False
        self.current = self._previewing
        self._previewing = None
        self.engine.unload()
        self.engine.route = "live"
        self._set(LIVE, effect=self.current.name, budget=self.budget)
        self.speak(f"{self.current.title} is live. Snap when you're ready.")
        return True

    def discard(self) -> None:
        if self.state != PREVIEW:
            return
        self._previewing = None
        self.engine.unload()
        self.engine.route = "live"
        self._set(LIVE if self.current else READY)

    # ── triggers ──────────────────────────────────────────────────────────────

    def snap(self) -> bool:
        """One snap. Spends a use, or nothing once the budget is gone.

        Snapping again during a run cuts it short and starts over, so a second snap is
        never swallowed by the first.
        """
        if self.state not in (READY, LIVE, RUNNING):
            return False
        if self.budget != UNLIMITED and self.used >= self.budget:
            return False
        spec = self.current
        if spec is None:
            spec = self._first()
        if spec is None:
            return False
        self.current = spec
        self.used += 1
        effect = self.engine.load(spec)
        self.engine.route = "live"
        self._run_until = self.clock() + spec.duration
        self._hold_until = self._run_until + spec.hold
        self.started = True
        self._set(RUNNING, effect=spec.name, used=self.used, budget=self.budget,
                  duration=spec.duration, hold=spec.hold)
        return True

    def default_name(self) -> str | None:
        """What a bare snap uses: whatever is current, else the Endgame snap, else anything."""
        if self.current is not None:
            return self.current.name
        if (self.root / "effects" / DEFAULT_EFFECT).is_dir():
            return DEFAULT_EFFECT
        catalog = self.catalog()
        return catalog[0][0] if catalog else None

    def _first(self) -> schema.EffectSpec | None:
        name = self.default_name()
        if not name:
            return None
        try:
            return schema.load(self.root / "effects" / name)
        except schema.SpecError:
            return None

    def tick(self) -> None:
        """Advance a run. Call once per rendered frame."""
        if self.state != RUNNING or self.engine.effect is None:
            return
        for path, gain in self.engine.effect.step_sounds():
            self.play_sound(path, gain)
        if self.clock() >= self._hold_until:
            self._finish_run()

    def _finish_run(self) -> None:
        self.engine.unload()
        if self.budget != UNLIMITED and self.used >= self.budget:
            self.stop("done")
        else:
            self.engine.route = "live"      # unload() idles the engine; keep the video going
            self._set(LIVE, effect=self.current.name if self.current else None,
                      used=self.used, budget=self.budget)

    # ── stop ──────────────────────────────────────────────────────────────────

    def stop(self, why: str = "") -> None:
        was = self.state
        self.state = OFF
        self.started = False
        self._previewing = None
        self.engine.unload()
        self.engine.route = "live"            # the camera keeps flowing plain after a stop
        self.used = 0
        if why == "done":
            self.speak("That's all the snaps. Camera effects off.")
        self.on_state(OFF, why=why, was=was)
