"""Game coach. "Hey Jarvis, be my Fortnite coach for this game."

How it works now, in plain terms:
  * You ask for it, and a COACH window with a live dot and an X stays up the whole time. Close it, or say
    "stop coaching", and capture stops at once.
  * The capture engine (capture.py) watches the game window locally at the best frame rate this PC can hold.
    Nothing leaves your computer while it is only watching.
  * A frame is sent to your Jarvis server only when something is worth asking about:
      - you ask ("coach, where should I land?", or the Ask button),
      - the scene changed sharply and then settled (a death screen, a new area, a match starting),
      - a cue you taught Jarvis asks for coaching,
      - a check-in while the action is live (default every 20 s, skipped while the picture is still).
    A minimum gap and a per-minute cap keep it from chattering or burning your vision quota.
  * One request at a time. The model replies PASS when there is nothing worth saying. Repeats are dropped.

The pure parts (parse_coach_command, clean_tip, is_repeat, TriggerPlanner) have no Qt and are covered by tests.
"""

from __future__ import annotations

import re
import threading
import time
from collections import deque
from typing import Callable, Optional

from PySide6.QtCore import QObject, Signal

from .widgetspec import _strip_lead

DEFAULT_INTERVAL, MIN_INTERVAL, MAX_INTERVAL = 20, 8, 300      # the check-in heartbeat, in seconds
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


def activity_word(avg_delta: float) -> str:
    return "calm" if avg_delta < 0.01 else "busy" if avg_delta > 0.05 else "moderate"


class TriggerPlanner:
    """Decides, frame by frame, whether this is a moment worth sending to the coach brain. Pure: you hand it
    the time and the frame's thumbnail change, it hands back a reason or None. No clocks of its own."""

    def __init__(self, heartbeat_s: float = DEFAULT_INTERVAL, min_gap_s: float = 6.0, max_per_min: int = 6,
                 scene_jump: float = 0.20, settle_s: float = 0.7, quiet_delta: float = 0.006) -> None:
        self.heartbeat_s, self.min_gap_s, self.max_per_min = heartbeat_s, min_gap_s, max_per_min
        self.scene_jump, self.settle_s, self.quiet_delta = scene_jump, settle_s, quiet_delta
        self._thumbs: deque = deque()            # (ts, thumb) over the last ~3 s
        self._recent_deltas: deque = deque()     # (ts, delta) over the last 5 s
        self._cut_at: Optional[float] = None
        self._sent: deque = deque()              # send times, last 60 s
        self.last_sent = -1e9

    def reset(self, now: float) -> None:
        self._thumbs.clear()
        self._recent_deltas.clear()
        self._cut_at = None
        self._sent.clear()
        self.last_sent = now                     # first check-in happens one heartbeat after starting

    def allowed(self, now: float, forced: bool = False) -> bool:
        while self._sent and now - self._sent[0] > 60:
            self._sent.popleft()
        if forced:
            return len(self._sent) < self.max_per_min * 2
        return len(self._sent) < self.max_per_min and now - self.last_sent >= self.min_gap_s

    def note_sent(self, now: float) -> None:
        self.last_sent = now
        self._sent.append(now)
        self._cut_at = None
        self._thumbs.clear()                     # the next cut is measured against the scene we just reported on

    def avg_delta(self) -> float:
        ds = [d for _, d in self._recent_deltas]
        return sum(ds) / len(ds) if ds else 0.0

    def feed(self, now: float, thumb, delta: float) -> Optional[str]:
        from .capture import thumb_delta
        self._recent_deltas.append((now, delta))
        while self._recent_deltas and now - self._recent_deltas[0][0] > 5:
            self._recent_deltas.popleft()
        self._thumbs.append((now, thumb))
        while self._thumbs and now - self._thumbs[0][0] > 3:
            self._thumbs.popleft()
        old = next(((t, th) for t, th in self._thumbs if now - t >= 1.5), None)
        if old is not None and thumb_delta(thumb, old[1]) >= self.scene_jump:
            self._cut_at = self._cut_at or now
        if self._cut_at is not None:
            if now - self._cut_at > 8:                              # never settled: it is just a busy scene
                self._cut_at = None
            elif delta < self.quiet_delta and now - self._cut_at >= self.settle_s and self.allowed(now):
                return "the scene changed sharply and settled"
        if now - self.last_sent >= self.heartbeat_s and self.allowed(now):
            if self.avg_delta() > self.quiet_delta:                 # skip the check-in while nothing is moving
                return "routine check-in while the action is live"
        return None


class Coach(QObject):
    """Owns the triggers and the one in-flight request. Frames come from the capture engine's thread; the
    PNG encode and the server call run on a worker so capture never waits on the network."""

    tip = Signal(str, str)        # (text, kind) kind: 'tip' | 'answer' | 'status'
    ended = Signal(str)           # why: 'user' | 'errors'
    _give_up = Signal()           # worker thread -> UI thread: too many failures in a row

    def __init__(self, ask_server: Callable[..., str], engine, cfg: Optional[dict] = None) -> None:
        """ask_server(png_b64, game, question, recent, trigger, activity) -> text.   engine: a CaptureEngine."""
        super().__init__()
        c = cfg or {}
        self._ask_server, self.engine = ask_server, engine
        self.active, self.paused, self.busy = False, False, False
        self.game, self.interval = "", clamp_interval(c.get("heartbeat_seconds", DEFAULT_INTERVAL))
        self._cfg = c
        self.planner = TriggerPlanner(self.interval, float(c.get("min_gap_seconds", 6)), int(c.get("max_per_minute", 6)))
        self.recent: list = []
        self.fails = 0
        self._gen = 0                     # bumps on stop so a late reply from an old session is ignored
        self._queued: Optional[tuple] = None
        self._give_up.connect(lambda: self.stop("errors"))

    # ----- lifecycle
    def start(self, game: str = "", interval: Optional[int] = None) -> None:
        self.game = game
        self.interval = clamp_interval(interval) if interval else clamp_interval(self._cfg.get("heartbeat_seconds", DEFAULT_INTERVAL))
        self.planner = TriggerPlanner(self.interval, float(self._cfg.get("min_gap_seconds", 6)),
                                      int(self._cfg.get("max_per_minute", 6)))
        self.planner.reset(time.monotonic())
        self.recent.clear()
        self.active, self.paused, self.busy, self.fails, self._queued = True, False, False, 0, None
        self._gen += 1
        self.engine.subscribe(self._on_frame)
        self.engine.hold("coach")

    def stop(self, why: str = "user") -> None:
        if not self.active:
            return
        self.active, self.busy = False, False
        self._gen += 1
        self.engine.unsubscribe(self._on_frame)
        self.engine.release("coach")
        self.ended.emit(why)

    def set_paused(self, paused: bool) -> None:
        self.paused = paused

    # ----- triggers
    def ask(self, question: str, trigger: str = "you asked") -> None:
        """Ask right now. Waits for the first frame if capture is still spinning up."""
        self._dispatch(trigger, question, forced=True)

    def cue_ask(self, question: str, label: str) -> None:
        if self.active and not self.paused:
            self._dispatch(f"a cue you taught me fired: {label}", question, forced=False)

    def _on_frame(self, frame) -> None:                       # capture thread
        if not self.active or self.paused:
            return
        reason = self.planner.feed(frame.ts, frame.thumb, frame.delta)       # always fed, so a cut during a reply is not missed
        if reason and not self.busy:
            self._dispatch(reason, "", forced=False)

    def _dispatch(self, trigger: str, question: str, forced: bool) -> None:
        now = time.monotonic()
        if not self.active or self.busy or (self.paused and not forced):
            return
        if not self.planner.allowed(now, forced=forced):
            return
        self.busy = True
        self.planner.note_sent(now)
        activity = activity_word(self.planner.avg_delta())
        threading.Thread(target=self._work, args=(self._gen, trigger, question, activity), daemon=True).start()

    # ----- the request
    def _work(self, gen: int, trigger: str, question: str, activity: str) -> None:
        err = None
        raw = ""
        try:
            from .capture import to_png_b64
            frame = self.engine.latest() or self.engine.wait_for_frame(2.0)
            png = to_png_b64(frame.bgr) if frame is not None else ""
            if not png:
                raise RuntimeError("no frame captured" + (f" ({self.engine.stats['error']})" if self.engine.stats.get("error") else ""))
            raw = self._ask_server(png, self.game, question, list(self.recent[-4:]), trigger, activity)
        except Exception as exc:                      # network, 404 on an old server, vision quota, no capture
            err = exc
        if gen != self._gen:
            return
        self.busy = False
        if err is not None:
            self.fails += 1
            if self.fails >= FAIL_LIMIT:
                self.tip.emit(f"Couldn't reach the coach brain ({type(err).__name__}: {err}). Stopping.", "status")
                self._give_up.emit()
            return
        self.fails = 0
        text = clean_tip(raw)
        if question:
            self.tip.emit(text or "I couldn't see enough on screen to answer that.", "answer")
        elif text and not is_repeat(text, self.recent):
            self.recent.append(text)
            self.tip.emit(text, "tip")
