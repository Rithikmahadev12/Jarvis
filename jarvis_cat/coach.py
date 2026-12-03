"""Game coach. "Hey Jarvis, be my Fortnite coach for this game."

How it works, in plain terms:
  * You ask for it. Nothing is sampled until you do, and a visible COACH window with a live dot and an X
    stays on screen the whole time. Close it, or say "stop coaching", and sampling stops at once.
  * Every `interval` seconds (default 30, never under 10) the cat grabs ONE frame of the screen under your
    mouse, shrinks it, and sends it to your Jarvis server's /api/cat/coach. The server asks a vision model for
    at most one short callout and replies "PASS" when there is nothing worth saying.
  * One request at a time. A slow reply never stacks up more. Repeats are dropped.
  * Say "coach, where should I land?" to ask a question right now.

The pure parts (parse_coach_command, clean_tip, is_repeat) have no Qt and are covered by tests.
"""

from __future__ import annotations

import re
import threading
from typing import Callable, Optional

from PySide6.QtCore import QObject, QTimer, Signal

from .widgetspec import _strip_lead

DEFAULT_INTERVAL, MIN_INTERVAL, MAX_INTERVAL = 30, 10, 300
MAX_TIP_CHARS = 240
FAIL_LIMIT = 3

_STOP = re.compile(
    r"^(?:(?:stop|end|quit|cancel|disable|kill|exit)\s+(?:the\s+|my\s+|being\s+my\s+|being\s+a\s+)?(?:[a-z']+\s+)?"
    r"coach(?:ing)?(?:\s+mode)?|turn\s+(?:the\s+|my\s+)?(?:[a-z']+\s+)?coach(?:ing)?(?:\s+mode)?\s+off|"
    r"coach(?:ing)?\s+off|no more coaching|that'?s enough coaching|coach,?\s+(?:stop|off|enough))$")
_START_A = re.compile(r"^(?:(?:be|become|act as|start being|go)\s+)?(?:my|our|a)\s+(?P<game>[a-z0-9' :.\-]{0,30}?)\s*"
                      r"coach(?P<rest>\b.*)$")
_START_B = re.compile(r"^coach me(?P<rest>\b.*)$")
_START_C = re.compile(r"^(?:start|begin|turn on|enable|activate|launch)\s+(?:the\s+|my\s+)?(?P<game>[a-z0-9' :.\-]*?)\s*"
                      r"coach(?:ing)?(?:\s+mode)?(?P<rest>\b.*)$")
_ASK = re.compile(r"^coach[,:]?\s+(?P<q>.+)$")
_EVERY = re.compile(r"\bevery\s+(?P<n>\d{1,3})\s*(?P<u>seconds?|secs?|s|minutes?|mins?|m)\b")
_OK_REST = re.compile(r"^(?:\s*|\s+(?:for|in|on|at|while|and|every|right|now|please|during|this|with|to|so)\b.*)$")
_NOISE = {"this", "the", "game", "match", "round", "for", "in", "on", "at", "while", "i'm", "im", "playing",
          "right", "now", "a", "my", "please", "session", "stream", "to"}


def _game_from(*chunks: str) -> str:
    """'fortnite' from 'fortnite' or ' for this game'. Words that are not a title are dropped."""
    for chunk in chunks:
        words = [w for w in re.findall(r"[a-z0-9']+", (chunk or "").lower()) if w not in _NOISE
                 and not re.fullmatch(r"every|\d+|seconds?|secs?|minutes?|mins?", w)]
        if words:
            return " ".join(words[:3])
    return ""


def _interval_from(text: str) -> Optional[int]:
    m = _EVERY.search(text)
    if not m:
        return None
    secs = int(m.group("n")) * (60 if m.group("u").startswith("m") else 1)
    return clamp_interval(secs)


def clamp_interval(seconds) -> int:
    try:
        return min(max(int(seconds), MIN_INTERVAL), MAX_INTERVAL)
    except (TypeError, ValueError):
        return DEFAULT_INTERVAL


def parse_coach_command(text: str) -> Optional[tuple]:
    """('start', game, interval|None) | ('stop',) | ('ask', question) | None."""
    t = _strip_lead(text)
    if not t or len(t) > 200:
        return None
    if _STOP.match(t):
        return ("stop",)
    for rx in (_START_A, _START_B, _START_C):
        m = rx.match(t)
        if m and _OK_REST.match(m.groupdict().get("rest", "") or ""):
            groups = m.groupdict()
            return ("start", _game_from(groups.get("game", ""), groups.get("rest", "")), _interval_from(t))
    m = _ASK.match(t)
    if m and not re.match(r"^(?:me|is|was|has|had|and|but|stop|off)\b", m.group("q")):
        return ("ask", m.group("q").strip(" ?.!"))
    return None


def clean_tip(raw: str) -> str:
    """The model's reply as one short plain sentence, or '' when it said PASS or nothing useful."""
    t = re.sub(r"[*_`#>]+", "", str(raw or ""))
    t = re.sub(r"https?://\S+", "", t)
    t = re.sub(r"\s+", " ", t).strip(" \"'")
    if not t or re.match(r"^(?:pass|nothing|n/a|none|no tip|no callout)\b[.!]?$", t, re.I):
        return ""
    if len(t) > MAX_TIP_CHARS:
        cut = t[:MAX_TIP_CHARS]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        t = cut[:end + 1] if end > 40 else cut.rstrip() + "…"
    return t


def is_repeat(tip: str, recent: list) -> bool:
    """True if tip says (nearly) what one of the last few tips already said."""
    words = set(re.findall(r"[a-z0-9']{3,}", tip.lower()))
    if not words:
        return True
    for old in recent[-4:]:
        ow = set(re.findall(r"[a-z0-9']{3,}", old.lower()))
        if ow and len(words & ow) / max(1, min(len(words), len(ow))) >= 0.7:
            return True
    return False


class Coach(QObject):
    """Owns the sampling loop. Frames are grabbed on the UI thread (Qt requires it), sent from a worker."""

    tip = Signal(str, str)        # (text, kind) kind: 'tip' | 'answer' | 'status'
    ended = Signal(str)           # why: 'user' | 'errors'
    _give_up = Signal()           # worker thread -> UI thread: too many failures in a row

    def __init__(self, ask_server: Callable[..., str], grab: Callable[[], str]) -> None:
        """ask_server(png_b64, game, question, recent) -> text.   grab() -> png_b64 ('' on failure)."""
        super().__init__()
        self._ask_server, self._grab = ask_server, grab
        self.active, self.paused, self.busy = False, False, False
        self.game, self.interval = "", DEFAULT_INTERVAL
        self.recent: list = []
        self.question = ""
        self.fails = 0
        self._gen = 0                     # bumps on stop so a late reply from an old session is ignored
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._give_up.connect(lambda: self.stop("errors"))

    def start(self, game: str = "", interval: Optional[int] = None) -> None:
        self.game = game
        self.interval = clamp_interval(interval) if interval else DEFAULT_INTERVAL
        self.recent.clear()
        self.active, self.paused, self.busy, self.fails = True, False, False, 0
        self._gen += 1
        self._timer.start(self.interval * 1000)
        QTimer.singleShot(2500, self._tick)          # first look shortly after the window appears

    def stop(self, why: str = "user") -> None:
        if not self.active:
            return
        self.active, self.busy = False, False
        self._gen += 1
        self._timer.stop()
        self.ended.emit(why)

    def set_paused(self, paused: bool) -> None:
        self.paused = paused

    def ask(self, question: str) -> None:
        self.question = question
        self._tick(force=True)

    def _tick(self, force: bool = False) -> None:
        if not self.active or self.busy or (self.paused and not force):
            return
        png = self._grab()
        if not png:
            return
        self.busy = True
        question, self.question = self.question, ""
        gen = self._gen
        threading.Thread(target=self._work, args=(gen, png, question), daemon=True).start()

    def _work(self, gen: int, png: str, question: str) -> None:
        try:
            raw = self._ask_server(png, self.game, question, list(self.recent[-4:]))
            err = None
        except Exception as exc:                      # network, 404 on an old server, vision quota
            raw, err = "", exc
        if gen != self._gen:
            return
        self.busy = False
        if err is not None:
            self.fails += 1
            if self.fails >= FAIL_LIMIT:
                self.tip.emit(f"Couldn't reach the coach brain ({type(err).__name__}). Stopping.", "status")
                self._give_up.emit()
            return
        self.fails = 0
        text = clean_tip(raw)
        if question:
            self.tip.emit(text or "I couldn't see enough on screen to answer that.", "answer")
        elif text and not is_repeat(text, self.recent):
            self.recent.append(text)
            self.tip.emit(text, "tip")
