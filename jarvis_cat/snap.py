"""Finger-snap detection from the mic, gated by the hand actually moving in frame.

A snap is not a clap. A clap rings for 40-100 ms and sits low; a finger snap is a
single 5-15 ms crack with almost all of its energy above 1 kHz and a hard tail.
So this reuses the clap's shape tests but with the opposite tolerances, and it adds
a gate the mic alone cannot provide: the hand has to be moving in the frame at the
time, which is what stops a pen drop, a door or a trackpad click firing it.

Two snaps of similar loudness, 0.14-0.55 s apart, with the hand moving through the
pair, is one snap signal. Nothing is recorded to disk; blocks are analysed in memory.
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass
from typing import Optional

import numpy as np

SAMPLE_RATE = 16000
BLOCK_MS = 10
BLOCK = SAMPLE_RATE * BLOCK_MS // 1000      # 160 samples
PRE_BLOCKS = 6                               # 60 ms of quiet required before the crack
EVAL_BLOCKS = 9                              # 90 ms judgement window
BODY_BLOCKS = 2                              # first 20 ms are the spectral sample
FFT_SIZE = 512
FREQS = np.fft.rfftfreq(FFT_SIZE, 1.0 / SAMPLE_RATE)
HANN = np.hanning(BODY_BLOCKS * BLOCK)

ABS_PEAK = 0.055            # per unit sensitivity; a snap is loud but short
ONSET_RATIO = 2.6           # jump over the running floor that counts as a crack
MAX_PRE = 0.32              # pre-onset rms must stay under this share of the peak
MIN_CENTROID = 1100.0       # Hz, below this is a clap, a knock or a thump
MAX_CENTROID = 9500.0       # Hz, above this is a mouse click or a tick
MIN_FLATNESS = 0.22         # tonal sounds (voice, whistles) sit far lower
MAX_TAIL = 0.30             # silent again 40-90 ms later, or it was a word
MIN_DECAY_MS = 0.0
MAX_DECAY_MS = 45.0         # snaps ring short; a clap or a slap rings longer
MIN_LOUD_BLOCKS = 1
MAX_LOUD_BLOCKS = 3
PEAK_MATCH = 2.0            # the two snaps may differ by at most this factor
REJECT_HOLD_S = 0.28


@dataclass(frozen=True)
class Snap:
    """One confirmed double snap."""
    at: float
    confidence: float
    peak: float


def _rms(block: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(block, dtype=np.float64)))) if block.size else 0.0


def _flatness(window: np.ndarray) -> float:
    """Geometric over arithmetic mean of the magnitude spectrum: 1.0 is white noise, ~0 is a tone."""
    n = min(len(window), FFT_SIZE)
    spec = np.abs(np.fft.rfft(window[:n] * HANN[:n], FFT_SIZE))[:FREQS.size]
    band = (FREQS >= 800) & (FREQS <= 12000)
    spec = spec[band] + 1e-12
    arith = float(np.mean(spec))
    if arith <= 0.0:
        return 0.0
    return float(np.exp(np.mean(np.log(spec))) / arith)


def _centroid(window: np.ndarray) -> float:
    n = min(len(window), FFT_SIZE)
    spec = np.abs(np.fft.rfft(window[:n] * HANN[:n], FFT_SIZE))[:FREQS.size]
    total = float(np.sum(spec)) + 1e-12
    return float(np.sum(FREQS * spec) / total)


def _decay_ms(window: np.ndarray, peak: float) -> float:
    hop = SAMPLE_RATE // 500                      # 2 ms steps
    env = [np.sqrt(np.mean(np.square(window[i:i + hop], dtype=np.float64)))
           for i in range(0, max(hop, len(window) - hop), hop)]
    for i, v in enumerate(env):
        if v < peak * 0.25:
            return i * 2.0
    return len(env) * 2.0


class HandMotionGate:
    """Is a hand actually moving in the frame right now.

    Fed normalised wrist coordinates (0-1). A still hand never trips it, so the mic
    tests alone can be lenient without the thing firing at every room noise.
    """

    WINDOW_S = 0.30
    MOVE_THRESHOLD = 0.035        # normalised units of travel inside the window
    HOLD_S = 0.45                 # a snap is confirmed after the motion, so keep it briefly

    def __init__(self) -> None:
        self._pts: deque = deque()
        self._last_move = 0.0

    def feed(self, x: Optional[float], y: Optional[float], now: Optional[float] = None) -> bool:
        now = time.monotonic() if now is None else now
        if x is not None and y is not None:
            self._pts.append((now, float(x), float(y)))
        while self._pts and now - self._pts[0][0] > self.WINDOW_S:
            self._pts.popleft()
        travel = 0.0
        prev = None
        for _, px, py in self._pts:
            if prev is not None:
                travel += abs(px - prev[0]) + abs(py - prev[1])
            prev = (px, py)
        if travel >= self.MOVE_THRESHOLD:
            self._last_move = now
            return True
        return False

    def busy(self, now: Optional[float] = None) -> bool:
        now = time.monotonic() if now is None else now
        return (now - self._last_move) <= self.HOLD_S

    def reset(self) -> None:
        self._pts.clear()
        self._last_move = 0.0


class SnapDetector:
    """Feed 10 ms audio blocks, get a Snap back when a real double snap lands."""

    def __init__(self, sensitivity: float = 1.0, min_gap: float = 0.14,
                 max_gap: float = 0.55, cooldown: float = 0.9) -> None:
        self.sensitivity = max(0.2, float(sensitivity))
        self.min_gap, self.max_gap, self.cooldown = min_gap, max_gap, cooldown
        self._prev = 0.0
        self._history: deque = deque(maxlen=EVAL_BLOCKS + PRE_BLOCKS + 2)
        self._pending: Optional[tuple] = None     # (at, peak, confidence)
        self._reject_until = 0.0
        self._cool_until = 0.0
        self._last_fire = 0.0

    # -- one block in ---------------------------------------------------
    def feed(self, block, now: Optional[float] = None) -> Optional[Snap]:
        now = time.monotonic() if now is None else now
        block = np.asarray(block, dtype=np.float32).ravel()
        if block.size == 0:
            return None
        rms = _rms(block)
        self._history.append((now, rms, block))
        floor = max(ABS_PEAK / self.sensitivity, self._prev * ONSET_RATIO)
        self._prev = max(rms, self._prev * 0.86)
        if now < self._cool_until or now < self._reject_until:
            return None
        if rms >= floor and rms >= ABS_PEAK / self.sensitivity:
            conf = self._judge(now)
            if conf is None:
                self._reject_until = now + REJECT_HOLD_S
                self._pending = None
                return None
            fired = self._pair(now, rms, conf)
            return fired
        if self._pending and now - self._pending[0] > self.max_gap:
            self._pending = None
        return None

    # -- shape judgement on the window that just opened -------------------
    def _judge(self, now: float) -> Optional[float]:
        rows = [r for r in self._history if now - r[0] <= 0.001]
        if not rows:
            return None
        peak = rows[-1][1]
        pre = [r[1] for r in self._history if 0.001 < now - r[0] <= (PRE_BLOCKS + 1) * BLOCK_MS / 1000]
        if len(pre) >= 3 and (sum(pre) / len(pre)) > peak * MAX_PRE:
            return None
        body = np.concatenate([r[2] for r in list(self._history)[-BODY_BLOCKS:]])
        if body.size < BLOCK:
            return None
        centroid, flat = _centroid(body), _flatness(body)
        if not (MIN_CENTROID <= centroid <= MAX_CENTROID) or flat < MIN_FLATNESS:
            return None
        window = np.concatenate([r[2] for r in list(self._history)[-EVAL_BLOCKS:]])
        if window.size:
            tail_rows = [r for r in self._history if 0.040 <= now - r[0] <= 0.090]
            if tail_rows:
                tail = sum(r[1] for r in tail_rows) / len(tail_rows)
                if tail > peak * MAX_TAIL:
                    return None
            if _decay_ms(window, peak) > MAX_DECAY_MS:
                return None
        loud = sum(1 for r in list(self._history)[-EVAL_BLOCKS:] if r[1] >= peak * 0.3)
        if not (MIN_LOUD_BLOCKS <= loud <= MAX_LOUD_BLOCKS):
            return None
        conf = 0.5 + 0.3 * min(1.0, flat / 0.5) + 0.2 * min(1.0, (centroid - MIN_CENTROID) / 2500.0)
        if self._pending:
            factor = max(peak, self._pending[1]) / max(1e-6, min(peak, self._pending[1]))
            if factor > PEAK_MATCH:
                return None
        return min(0.99, conf)

    # -- pairing ---------------------------------------------------------
    def _pair(self, now: float, peak: float, conf: float) -> Optional[Snap]:
        if self._pending is None:
            self._pending = (now, peak, conf)
            return None
        gap = now - self._pending[0]
        if not (self.min_gap <= gap <= self.max_gap):
            self._pending = (now, peak, conf) if gap > self.max_gap else self._pending
            return None
        combined = (conf + self._pending[2]) / 2.0 + (0.05 if gap < 0.35 else 0.0)
        self._pending = None
        self._cool_until = now + self.cooldown
        self._last_fire = now
        return Snap(now, round(min(0.99, combined), 3), peak)

    def reset(self) -> None:
        self._prev = 0.0
        self._history.clear()
        self._pending = None
        self._reject_until = self._cool_until = 0.0


class SnapSignal:
    """Audio detector + hand gate: only a snap made by a moving hand comes out."""

    def __init__(self, detector: Optional[SnapDetector] = None,
                 gate: Optional[HandMotionGate] = None) -> None:
        self.detector = detector or SnapDetector()
        self.gate = gate or HandMotionGate()

    def feed(self, block, hand: Optional[tuple] = None, now: Optional[float] = None) -> Optional[Snap]:
        now = time.monotonic() if now is None else now
        if hand is not None:
            self.gate.feed(hand[0], hand[1], now)
        snap = self.detector.feed(block, now)
        if snap and self.gate.busy(now):
            return snap
        return None

    def reset(self) -> None:
        self.detector.reset()
        self.gate.reset()
