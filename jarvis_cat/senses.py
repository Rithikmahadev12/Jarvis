"""Senses: the glue between the capture engine, taught cues, the overlay counters and the coach.

The controller owns one Senses. It does four things:
  * restores the cues you taught earlier and keeps capture running while any exist,
  * runs every captured frame through the cue set (on the capture thread, kept cheap),
  * turns a fired cue into its action on the UI thread: bump a counter, say a line, or ask the coach,
  * handles "learn it", "forget the chest cue" and "what are you watching for".

There is nothing about any particular game in here. Which counter a cue feeds, and what it looks like, is
whatever you showed it.
"""

from __future__ import annotations

import time
from typing import Optional

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication

from . import config
from .capture import CaptureEngine, focus_window
from .cues import CueEvent, CueSet, CueStore, learn_template
from .hotkeys import Hotkeys

SAY_GAP_S = 5.0
ARM_SECONDS = 90
LEARN_HOTKEY = "ctrl+alt+l"


class Senses(QObject):
    say = Signal(str)                 # a sentence the cat should say
    coach_ask = Signal(str, str)      # (question, cue label) for a cue whose action is "coach"
    _cue_event = Signal(object)       # capture thread -> UI thread
    _hotkey = Signal(str)

    def __init__(self, cfg: dict, overlays, engine: Optional[CaptureEngine] = None,
                 store: Optional[CueStore] = None) -> None:
        super().__init__()
        self.cfg = (cfg or {}).get("capture") or {}
        self.overlays = overlays
        self.engine = engine or CaptureEngine(self.cfg)
        self.cues = CueSet()
        self.store = store or CueStore(config.LOG_DIR / "cues.json")
        self._picker = None
        self._pending: tuple = ("", False)           # label, anywhere for the picker that is open
        self._return_hwnd = 0
        self._last_say: dict = {}
        self._hk: Optional[Hotkeys] = None
        self._cue_event.connect(self._on_cue_event)
        self._hotkey.connect(lambda tag: self.begin_learn() if tag == "learn" else None)
        self.engine.subscribe(self._on_frame)

    # ----- startup / shutdown
    def restore(self) -> int:
        n = 0
        for spec in self.store.load():
            if self.cues.add(spec):
                n += 1
        self._sync_engine()
        if self.cfg.get("hotkeys", True):
            self._bind_hotkey()
        return n

    def _bind_hotkey(self) -> None:
        if self._hk is not None:
            return
        self._hk = Hotkeys(lambda tag: self._hotkey.emit(tag),
                           lambda combo, why: self.say.emit(f"{combo} didn't work, {why}"))
        self._hk.start()
        self._hk.register(LEARN_HOTKEY, "learn")

    def shutdown(self) -> None:
        try:
            if self._hk is not None:
                self._hk.stop()
        finally:
            self.engine.stop()

    def _sync_engine(self) -> None:
        """Capture runs while there is a cue to watch for (the coach holds it separately)."""
        if len(self.cues):
            self.engine.hold("cues")
        else:
            self.engine.release("cues")

    def _save(self) -> None:
        self.store.save(self.cues.specs())

    # ----- frames and events
    def _on_frame(self, frame) -> None:                   # capture thread
        for ev in self.cues.on_frame(frame.bgr, frame.ts):
            self._cue_event.emit(ev)

    def _on_cue_event(self, ev: CueEvent) -> None:        # UI thread
        a = ev.action
        if a["type"] == "counter":
            ok, _msg = self.overlays.bump(a.get("target", ""), int(a.get("delta", 1)))
            if not ok:                                    # you closed that counter with its X: stop counting for it
                self.cues.remove(ev.label)
                self._save()
                self._sync_engine()
                self.say.emit(f"That counter's gone, so I stopped watching for {ev.label}.")
        elif a["type"] == "say":
            now = time.monotonic()
            if now - self._last_say.get(ev.cue_id, -1e9) >= SAY_GAP_S:
                self._last_say[ev.cue_id] = now
                self.say.emit(a.get("text", ""))
        elif a["type"] == "coach":
            self.coach_ask.emit(a.get("question", ""), ev.label)

    # ----- voice commands
    def handle(self, cmd: tuple) -> str:
        """Run a parsed cue command and return the sentence to say."""
        kind = cmd[0]
        if kind == "learn":
            return self.begin_learn(cmd[1], bool(cmd[2]))
        if kind == "forget":
            n = self.cues.remove(cmd[1])
            self._save()
            self._sync_engine()
            return f"Forgot {n} cue{'s' if n != 1 else ''}." if n else "I'm not watching for anything like that."
        if not len(self.cues):
            return "I'm not watching for anything yet. Say learn it when the thing is on screen."
        names = ", ".join(c.label for c in self.cues.cues.values())
        return f"Watching for: {names}."

    def begin_learn(self, label: str = "", anywhere: bool = False) -> str:
        """Open the teach screen on the last few seconds of the game. If capture is not running yet, start it and
        ask the user to say it again once the thing is on screen."""
        if self._picker is not None:
            return ""
        if not self.engine.running():
            self.engine.hold("learning")
            QTimer.singleShot(ARM_SECONDS * 1000, lambda: self.engine.release("learning"))
            return (f"I'm watching your game now. When the thing is on screen, say learn it, "
                    f"or press Ctrl+Alt+L. I'll stay ready for {ARM_SECONDS} seconds.")
        frames = self.engine.recent(6.0)
        if len(frames) < 2:
            last = self.engine.wait_for_frame(1.0)
            frames = [last] if last is not None else []
        if not frames:
            why = self.engine.stats.get("error") or "no frames yet"
            return f"I can't see your screen yet ({why})."
        # the ring holds ~4 frames a second; keep the newest 24 so stepping back stays quick
        from .cuepicker import CuePicker
        tgt = self.engine.target()
        self._return_hwnd = tgt.hwnd if tgt else 0
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        self._pending = (label, anywhere)
        self._picker = CuePicker(frames[-24:], screen.geometry(),
                                 "Drag a box around the thing to watch for" + (f" ({label})" if label else ""))
        self._picker.picked.connect(self._on_picked)
        self._picker.cancelled.connect(self._on_cancelled)
        self._picker.show()
        self._picker.raise_()
        self._picker.activateWindow()
        return ""

    def _on_cancelled(self) -> None:
        self._picker = None
        focus_window(self._return_hwnd)

    def _on_picked(self, frame_bgr, box) -> None:
        self._picker = None
        focus_window(self._return_hwnd)
        label, anywhere = self._pending
        title = self._counter_title(label)
        spec, msg = learn_template(frame_bgr, box, label=label or title, anywhere=anywhere,
                                   action={"type": "counter", "target": title, "delta": 1})
        if not spec:
            self.say.emit(msg)
            return
        self.cues.add(spec)
        self._save()
        self._sync_engine()
        self.engine.release("learning")
        where = "anywhere on screen" if anywhere else "around where you showed me"
        self.say.emit(f"Got it. I'll add one to {title} each time I see that, {where}.")

    def _counter_title(self, label: str) -> str:
        """The counter this cue should feed: the one you just made, else a new one named for the cue."""
        try:
            hits = self.overlays.find(label or "", ("counter",)) or self.overlays.find("", ("counter",))
        except Exception:
            hits = []
        if hits:
            return str(hits[0].spec.get("title") or "Count")
        title = (label or "Seen").strip().capitalize()[:40]
        self.overlays.spawn({"kind": "counter", "title": title, "step": 1}, announce=False)
        return title
