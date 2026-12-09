"""Game coach. "Hey Jarvis, be my Fortnite coach for this game."

How it works, in plain terms:
  * You ask for it. Nothing is sampled until you do, and a visible COACH window with a live dot and an X
    stays on screen the whole time. Close it, or say "stop coaching", and sampling stops at once.
  * Every `interval` seconds (default 30, never under 10) the cat grabs ONE frame of the screen under your
    mouse, shrinks it, and sends it to your Jarvis server's /api/cat/coach. The server asks a vision model for
    at most one short callout and replies "PASS" when there is nothing worth saying.
  * One request at a time. A slow reply never stacks up more. Repeats are dropped.
  * Say "coach, where should I land?" to ask a question right now.

FAST MODE (FastCoach, the default): same rules, same visible window, but it watches at about 2 frames a second.
  * The cat grabs a small JPEG every 500 ms and compares a 32x18 grayscale thumbnail to the last frame it sent.
    Nothing changed on screen (menu, loading, spectating) means nothing is sent.
  * Frames go straight to Ollama running on Jarvis's sandbox PC. One request at a time, and the NEWEST frame always
    wins: while the model is busy, older frames are simply replaced. A reply to a frame older than MAX_AGE is dropped.
  * Callouts are spaced at least TIP_GAP seconds apart so the coach talks about what matters instead of everything.
  * If the sandbox can't be reached it falls back to the slow server path (one look per SERVER_GAP seconds).

The pure parts (parse_coach_command, clean_tip, is_repeat, frame_delta, fast_prompt) have no Qt and are covered by tests.
"""

from __future__ import annotations

import re
import threading
import time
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


# ------------------------------------------------------------------------------------------- fast mode
DEFAULT_FPS, MIN_FPS, MAX_FPS = 2.0, 0.5, 4.0
FRAME_WIDTH, ASK_WIDTH = 448, 768     # px wide: watching frames stay tiny, an explicit question gets a closer look
DIFF_MIN = 3.0                        # mean absolute change (0..255) on the thumbnail that counts as "something moved"
IDLE_REFRESH = 10.0                   # look again after this many seconds even if nothing moved
MAX_AGE = 8.0                         # drop a reply to a frame older than this: the moment has passed
TIP_GAP, MIN_TIP_GAP, MAX_TIP_GAP = 6.0, 3.0, 120.0
SERVER_GAP = 10.0                     # slow fallback path: one look per this many seconds
KEEPALIVE_EVERY = 60                  # seconds between heartbeats that keep the sandbox PC from idling out
BOOT_POLL, BOOT_LIMIT = 4.0, 12 * 60  # first ever start installs Ollama and pulls the model: allow minutes


def clamp_fps(value) -> float:
    try:
        return min(max(float(value), MIN_FPS), MAX_FPS)
    except (TypeError, ValueError):
        return DEFAULT_FPS


def clamp_gap(value) -> float:
    try:
        return min(max(float(value), MIN_TIP_GAP), MAX_TIP_GAP)
    except (TypeError, ValueError):
        return TIP_GAP


def frame_delta(a: Optional[bytes], b: Optional[bytes]) -> float:
    """Mean absolute difference of two equal-size grayscale thumbnails, 0..255. Missing or mismatched = 255 (changed)."""
    if not a or not b or len(a) != len(b):
        return 255.0
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def fast_prompt(game: str, question: str, recent: list) -> str:
    """Short, blunt instructions: small vision models answer short prompts far better than long rule lists."""
    g = (game or "").strip()[:40] or "a video game"
    if question:
        return f"This is a screenshot of {g}. {str(question).strip()[:300]} Answer in one short sentence."
    avoid = "; ".join(str(r)[:80] for r in (recent or [])[-3:])
    avoid = f" Do not repeat: {avoid}." if avoid else ""
    return (f"This is a screenshot of {g}. You are the player's coach. In under 15 words, give the single most useful "
            f"thing to do right now: storm or zone, low health, low materials, an enemy nearby, or a better position."
            f"{avoid} If this is a menu, lobby or loading screen, answer exactly: PASS")


class FastCoach(Coach):
    """~2 fps capture, newest-frame-wins analysis on Jarvis's sandbox PC. Same signals as Coach, so the UI is unchanged.

    Threads: capture runs on the UI thread (Qt needs it), one worker does the network, one short-lived boot thread
    wakes the sandbox. Everything the UI thread must touch (timers) goes through signals.
    """

    fast = True
    _ready = Signal(str, str)          # boot thread -> UI thread: (url, model)
    _boot_failed = Signal(str)         # boot thread -> UI thread: why

    def __init__(self, ask_server: Callable[..., str], grab_fast: Callable[[int], Optional[tuple]],
                 open_session: Callable[[], dict], keepalive: Callable[[], bool],
                 ask_direct: Callable[[str, str, str, str], str], fps=None, tip_gap=None, max_age: float = MAX_AGE,
                 clock: Callable[[], float] = time.monotonic) -> None:
        """grab_fast(width) -> (jpeg_b64, thumbnail_bytes) | None.   open_session() -> {'ready', 'url', 'model'}.
        keepalive() -> bool sandbox still alive.   ask_direct(url, model, prompt, jpeg_b64) -> text."""
        super().__init__(ask_server, lambda: "")
        self._grab_fast, self._open_session, self._keepalive, self._ask_direct = grab_fast, open_session, keepalive, ask_direct
        self.fps, self.default_gap, self.tip_gap = clamp_fps(fps), clamp_gap(tip_gap), clamp_gap(tip_gap)
        self.max_age, self._clock = max_age, clock
        self.mode = "boot"             # boot (waking the PC) | direct (fast path) | server (slow fallback)
        self.url = self.model = ""
        self.latency = 0.0
        self._slot: Optional[tuple] = None          # (captured_at, jpeg_b64, thumb, question): ONE slot, newest wins
        self._lock = threading.Lock()
        self._last_sig: Optional[bytes] = None
        self._last_sent = self._last_tip = 0.0
        self._cap_timer = QTimer(self)
        self._cap_timer.timeout.connect(self._capture)
        self._ka_timer = QTimer(self)
        self._ka_timer.timeout.connect(self._ping)
        self._ready.connect(self._on_ready)
        self._boot_failed.connect(self._on_boot_failed)

    # ------------------------------------------------------------------ lifecycle
    def start(self, game: str = "", interval: Optional[int] = None) -> None:
        """`interval` (from "...every 20 seconds") is the minimum gap between spoken callouts in fast mode."""
        self.game = game
        self.tip_gap = clamp_gap(interval) if interval else self.default_gap
        self.interval = int(self.tip_gap)
        self.recent.clear()
        self.active, self.paused, self.busy, self.fails = True, False, False, 0
        self.mode, self.latency = "boot", 0.0
        with self._lock:
            self._slot = None
        self._last_sig, self._last_sent, self._last_tip = None, 0.0, 0.0
        self._gen += 1
        gen = self._gen
        self.tip.emit("Waking Jarvis's PC\u2026", "status")
        threading.Thread(target=self._boot, args=(gen,), daemon=True).start()
        threading.Thread(target=self._loop, args=(gen,), daemon=True).start()

    def stop(self, why: str = "user") -> None:
        if not self.active:
            return
        self._cap_timer.stop()
        self._ka_timer.stop()
        with self._lock:
            self._slot = None
        super().stop(why)

    def ask(self, question: str) -> None:
        """Answer a spoken question about what is on screen right now, using a closer look than the watching frames."""
        if self.mode == "boot":
            self.tip.emit("Still waking Jarvis's PC, one moment.", "status")
            return
        frame = self._grab_fast(ASK_WIDTH)
        if frame:
            self.on_frame(frame[0], frame[1], question or "What should I do right now?")

    # ------------------------------------------------------------------ boot
    def _boot(self, gen: int) -> None:
        deadline = self._clock() + BOOT_LIMIT
        while gen == self._gen and self._clock() < deadline:
            try:
                info = self._open_session() or {}
            except Exception as exc:
                if gen == self._gen:
                    self._boot_failed.emit(str(exc)[:160] or type(exc).__name__)
                return
            if info.get("ready") and info.get("url"):
                if gen == self._gen:
                    self._ready.emit(str(info["url"]), str(info.get("model") or ""))
                return
            time.sleep(BOOT_POLL)
        if gen == self._gen:
            self._boot_failed.emit("Jarvis's PC took too long to start.")

    def _on_ready(self, url: str, model: str) -> None:
        if not self.active:
            return
        self.url, self.model, self.mode, self.fails = url, model, "direct", 0
        self._cap_timer.start(int(1000 / self.fps))
        self._ka_timer.start(KEEPALIVE_EVERY * 1000)
        self.tip.emit(f"Watching at {self.fps:g} frames a second.", "status")

    def _on_boot_failed(self, why: str) -> None:
        if not self.active:
            return
        self.mode, self.fails = "server", 0
        self._cap_timer.start(int(1000 / self.fps))
        self.tip.emit(f"Jarvis's PC isn't available ({why}). Using the slow path: one look every "
                      f"{int(SERVER_GAP)} seconds.", "status")

    def _ping(self) -> None:
        if self.active and self.mode == "direct":
            threading.Thread(target=self._keepalive_work, args=(self._gen,), daemon=True).start()

    def _keepalive_work(self, gen: int) -> None:
        try:
            alive = self._keepalive()
        except Exception:
            return                                   # a missed heartbeat is not fatal; the next one retries
        if not alive and gen == self._gen and self.mode == "direct":
            self.mode = "boot"                       # sandbox was reaped: stop sending, wake it again
            self.tip.emit("Jarvis's PC went to sleep. Waking it.", "status")
            self._boot(gen)

    # ------------------------------------------------------------------ capture (UI thread)
    def _capture(self) -> None:
        if not self.active or self.paused or self.mode not in ("direct", "server"):
            return
        frame = self._grab_fast(FRAME_WIDTH)
        if frame:
            self.on_frame(frame[0], frame[1])

    def on_frame(self, jpeg_b64: str, thumb: Optional[bytes], question: str = "") -> bool:
        """Gate a captured frame into the single slot. True if it will be analysed (an older unsent frame is replaced)."""
        now = self._clock()
        forced = bool(question) or self.mode == "server"
        if not forced and frame_delta(thumb, self._last_sig) < DIFF_MIN and now - self._last_sent < IDLE_REFRESH:
            return False
        with self._lock:
            self._slot = (now, jpeg_b64, thumb, question)
        return True

    # ------------------------------------------------------------------ worker
    def _loop(self, gen: int) -> None:
        while gen == self._gen:
            if not self.process_one(gen):
                time.sleep(0.05)

    def process_one(self, gen: Optional[int] = None) -> bool:
        """Analyse the newest frame if there is one. True if it did any work (the loop sleeps briefly otherwise)."""
        gen = self._gen if gen is None else gen
        with self._lock:
            slot, self._slot = self._slot, None
        if not slot:
            return False
        captured, jpeg, thumb, question = slot
        now = self._clock()
        if self.paused and not question:
            return False
        if self.mode == "server" and not question and now - self._last_sent < SERVER_GAP:
            return False                              # slow path: drop the frame, a newer one will come
        self._last_sig, self._last_sent = thumb, now
        self.busy = True
        try:
            if self.mode == "direct":
                raw = self._ask_direct(self.url, self.model, fast_prompt(self.game, question, self.recent), jpeg)
            else:
                raw = self._ask_server(jpeg, self.game, question, list(self.recent[-4:]))
            err = None
        except Exception as exc:
            raw, err = "", exc
        if gen != self._gen:
            return True
        self.busy = False
        if err is not None:
            self._on_error(err)
            return True
        self.fails = 0
        done = self._clock()
        age = done - captured
        self.latency = age if not self.latency else 0.7 * self.latency + 0.3 * age
        text = clean_tip(raw)
        if question:
            self.tip.emit(text or "I couldn't see enough on screen to answer that.", "answer")
        elif age <= self.max_age and text and not is_repeat(text, self.recent) and done - self._last_tip >= self.tip_gap:
            self._last_tip = done
            self.recent.append(text)
            self.tip.emit(text, "tip")
        return True

    def _on_error(self, err: Exception) -> None:
        self.fails += 1
        if self.fails < FAIL_LIMIT:
            return
        self.fails = 0
        if self.mode == "direct":
            self.mode = "server"                       # worker thread: only flips a flag, timers keep running
            self.tip.emit(f"Jarvis's PC stopped answering ({type(err).__name__}). Using the slow path.", "status")
            return
        self.tip.emit(f"Couldn't reach the coach brain ({type(err).__name__}). Stopping.", "status")
        self._give_up.emit()
