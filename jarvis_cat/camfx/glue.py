"""The wiring between the voice, the notch, the panel and the engine.

Mixed into the controller so the commands sit beside the other spoken ones. All
the camera, audio and Qt work is created on first use and torn down on stop, so
nothing runs while the mode is off.

Commands (spoken, after "hey jarvis"):
  start camera effects / stop camera effects
  snap / for the next three snaps
  make an effect where ... / use effect <name> / next effect
  go live / discard
"""

from __future__ import annotations

import os
import re
import sys
import threading
import time

import numpy as np
from PySide6.QtCore import QTimer

from . import camera as camera_mod
from . import generate, schema, session, vcam
from .engine import Engine
from .panel import Palette
from .snap import SnapDetector

NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
           "seven": 7, "eight": 8, "nine": 9, "ten": 10, "a": 1, "an": 1}

_START = re.compile(r"\b(?:start|turn on|enable|open)\b.*\b(?:camera|cam)\s*(?:fx|effects)\b|\bstart effects\b", re.I)
_STOP = re.compile(r"\b(?:stop|turn off|disable|end)\b.*\b(?:camera|cam)?\s*(?:fx|effects)\b|\beffects off\b", re.I)
_SNAP = re.compile(r"^(?:snap|do a snap|snap now|snap please)[.!]?$|\bjarvis,? snap\b", re.I)
_USES = re.compile(r"\bfor the next (\d+|one|two|three|four|five|six|seven|eight|nine|ten|a|an) snaps?\b", re.I)
_MAKE = re.compile(r"\b(?:make|create|build|new)\b.*?\beffect\b(?:\s+(?:where|that|which|with|of)\b)?(.*)$", re.I)
_USE = re.compile(r"\b(?:use|run|play|try|preview|pick)\b(?:\s+the)?(?:\s+effect)?\s+(.+?)(?:\s+effect)?[.!]?$", re.I)
_NEXT = re.compile(r"\b(?:next|another|random)\b.*\beffect\b|^next$|^another$|^random effect$", re.I)
_GO = re.compile(r"^(?:go live|live|looks good|use it|keep it|send it|that one|good)[.!]?$", re.I)
_DISCARD = re.compile(r"^(?:discard|not that one|scrap it|throw it away)[.!]?$", re.I)


class CamfxMixin:
    """Needs the controller's speak(), say(), notch and listener attributes."""

    def _camfx_init(self) -> None:
        self._camfx = None
        self._camfx_panel = None
        self._camfx_snap = None
        self._camfx_plate_timer = None
        self._camfx_poll = None
        self._camfx_last = None
        self._camfx_base_tap = None

    # ── voice ────────────────────────────────────────────────────────────────

    def voice_camfx(self, text: str) -> bool:
        """Handle an effects command. True when it was one."""
        said = (text or "").strip()
        if not said:
            return False
        if self._camfx is None and not (_START.search(said) or _MAKE.search(said)):
            return False

        match = _USES.search(said)
        if match and self._camfx is not None:
            word = match.group(1).lower()
            count = int(word) if word.isdigit() else NUMBERS.get(word, 1)
            self._camfx.set_budget(count)
            self.say(f"{count} snaps", 2200)
            self.speak(f"{count} snaps, then it goes off by itself.")
            return True
        if _STOP.search(said) and not _START.search(said):
            self.camfx_stop()
            return True
        if _SNAP.search(said):
            self.camfx_snap()
            return True
        if _GO.match(said) and self._camfx is not None and self._camfx.state == session.PREVIEW:
            self._camfx.go_live()
            return True
        if _DISCARD.match(said) and self._camfx is not None and self._camfx.state == session.PREVIEW:
            self._camfx.discard()
            self.speak("Dropped it.")
            return True
        if _MAKE.search(said):
            what = _MAKE.search(said).group(1).strip(" .!")
            if what:
                self.camfx_make(what)
                return True
        if _NEXT.search(said):
            self.camfx_next()
            return True
        match = _USE.search(said)
        if match and self._camfx is not None:
            self.camfx_use(match.group(1).strip(" .!"))
            return True
        if _START.search(said):
            self.camfx_start()
            return True
        return False

    # ── start and stop ───────────────────────────────────────────────────────

    def camfx_start(self, effect: str | None = None, uses: int = 1) -> bool:
        if vcam.installed():
            sink = vcam.make(camera_mod.W, camera_mod.H)
            if not sink.open():
                self.say(f"Virtual camera did not open: {sink.problem}", 5000)
                self.speak("The virtual camera did not open.")
                return False
        else:
            sink = vcam.FakeSink(camera_mod.W, camera_mod.H)
            self.say("No virtual camera installed: this is the on-screen preview", 5000)
            self.speak("No virtual camera yet. Let me show it on screen instead, and run the installer when you're ready.")
        engine = Engine((camera_mod.W, camera_mod.H), sink)
        engine.on_preview = self._camfx_preview
        self._camfx = session.Session(engine, self._camfx_root(), on_state=self._camfx_state,
                                      speak=lambda t: self.speak(t), play_sound=self._camfx_sound)
        cam = None
        try:
            cam = camera_mod.Camera()
            if not cam.open():
                cam = None
        except Exception:
            cam = None
        if cam is None:
            cam = camera_mod.Synthetic()
        self._camfx_cam = cam
        cam.on_frame = engine.frame
        cam.start()
        self._camfx_panel_open()
        self._camfx_audio_on()
        if not self._camfx.start(effect, uses):
            self.camfx_stop()
            return False
        self._camfx_plate_timer = QTimer(self)
        self._camfx_plate_timer.setSingleShot(True)
        self._camfx_plate_timer.timeout.connect(lambda: self._camfx and self._camfx.armed())
        self._camfx_plate_timer.start(1300)
        self._camfx_poll = QTimer(self)
        self._camfx_poll.timeout.connect(self._camfx_tick)
        self._camfx_poll.start(120)
        return True

    def camfx_stop(self) -> None:
        if self._camfx is None:
            self.say("Camera effects are off", 2000)
            return
        self._camfx.stop("voice")
        self._camfx_cam.stop()
        self._camfx.engine.close()
        self._camfx_audio_off()
        if self._camfx_poll:
            self._camfx_poll.stop()
        self._camfx = None
        self._camfx_last = None
        if self._camfx_panel:
            self._camfx_panel.hide()
        self.speak("Effects camera off.")

    def camfx_snap(self) -> None:
        if self._camfx is None:
            return
        if self._camfx.snap():
            self.say("snap", 900)
        else:
            self.say("no snaps left", 1600)

    # ── effects ──────────────────────────────────────────────────────────────

    def camfx_use(self, name: str) -> None:
        if self._camfx is None:
            self.camfx_start(name)
            return
        spec = self._camfx.load_effect(name)
        if spec is None:
            self.speak(f"There's no effect called {name}.")
            return
        self._camfx.current = spec
        self._camfx.preview(spec)

    def camfx_next(self) -> None:
        if self._camfx is None:
            return
        catalog = self._camfx.catalog()
        if not catalog:
            return
        names = [name for name, _ in catalog]
        current = self._camfx.current.name if self._camfx.current else ""
        nxt = names[(names.index(current) + 1) % len(names)] if current in names else names[0]
        self.camfx_use(nxt)

    def camfx_make(self, description: str) -> None:
        self.say(f"building: {description}", 3000)
        self.speak("Making that one.")

        def work() -> None:
            ask = None
            if getattr(self, "brain_ok", False):
                ask = lambda p: self.client.chat(p)      # noqa: E731
            made = generate.create(description, self._camfx_root(), ask=ask)
            if self._camfx:
                QTimer.singleShot(0, lambda: self._camfx_made(made))

        threading.Thread(target=work, daemon=True).start()

    def _camfx_made(self, made: dict) -> None:
        if not self._camfx or not made.get("spec"):
            self.speak("It didn't come out. " + "; ".join(made.get("problems", []))[:200])
            return
        for problem in made.get("problems", [])[:3]:
            print(f"  camfx   : {problem}")
        if self._camfx.state == session.OFF:
            self.camfx_start()
        self._camfx.preview(made["spec"])
        self.speak(f"{made['spec'].title} is ready. Go live, or discard it.")

    # ── audio ────────────────────────────────────────────────────────────────

    def _camfx_audio_on(self) -> None:
        self._camfx_snap = SnapDetector(on_snap=self._camfx_on_snap)
        listener = getattr(self, "listener", None)
        if listener is not None and getattr(listener, "tap", None) is not None:
            self._camfx_base_tap = listener.tap
            listener.tap = self._camfx_tap

    def _camfx_audio_off(self) -> None:
        listener = getattr(self, "listener", None)
        if listener is not None and self._camfx_base_tap is not None:
            listener.tap = self._camfx_base_tap
        self._camfx_base_tap = None
        self._camfx_snap = None

    def _camfx_tap(self, block, now: float) -> None:
        if self._camfx_snap is not None and not getattr(self.speaker, "speaking", False):
            self._camfx_snap.feed(block, now)
        if self._camfx_base_tap:
            self._camfx_base_tap(block, now)

    def _camfx_on_snap(self) -> None:
        session_ref = self._camfx
        if session_ref is not None and session_ref.state in (session.READY, session.LIVE):
            QTimer.singleShot(0, self.camfx_snap)       # the mic thread is not the GUI thread

    def _camfx_sound(self, path, gain: float = 0.8) -> None:
        if not os.path.exists(path):
            return

        def play() -> None:
            try:
                if sys.platform == "win32":
                    import winsound
                    winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            except Exception:
                pass
        threading.Thread(target=play, daemon=True).start()

    # ── ui ───────────────────────────────────────────────────────────────────

    def _camfx_root(self):
        from .. import config
        return type(self)._camfx_root_dir if hasattr(type(self), "_camfx_root_dir") else config.repo_root()

    def _camfx_panel_open(self) -> None:
        if self._camfx_panel is None:
            self._camfx_panel = Palette()
            self._camfx_panel.picked.connect(self.camfx_use)
            self._camfx_panel.go_live.connect(lambda: self._camfx and self._camfx.go_live())
            self._camfx_panel.discard.connect(lambda: self._camfx and self._camfx.discard())
            self._camfx_panel.stop.connect(self.camfx_stop)
            self._camfx_panel.shot.connect(lambda: self._camfx and self._camfx.engine.capture_plate())
            self._camfx_panel.set_effects(self._camfx.catalog())
        self._camfx_panel.place()
        self._camfx_panel.show()

    def _camfx_preview(self, frame) -> None:
        self._camfx_last = frame

    def _camfx_tick(self) -> None:
        if self._camfx is None:
            return
        self._camfx.tick()
        if self._camfx_panel and self._camfx_last is not None:
            self._camfx_panel.show_frame(self._camfx_last)
            self._camfx_last = None

    def _camfx_state(self, state: str, **info) -> None:
        labels = {session.ARMING: "effects camera: hold on", session.READY: "effects camera on",
                  session.PREVIEW: "previewing", session.LIVE: "effect live", session.RUNNING: "running",
                  session.OFF: "effects off"}
        if self._camfx_panel:
            self._camfx_panel.set_state(state, **info)
        notch = getattr(self, "notch", None)
        if notch is not None:
            try:
                notch.tile("camfx", labels.get(state, state), f"{info.get('budget', '')} left".strip())
            except Exception:
                pass
        if state == session.RUNNING:
            self.say(info.get("effect", "effect").replace("_", " "), 1600)
