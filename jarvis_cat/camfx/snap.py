"""Snap detection.

A finger snap in a microphone is a very short broadband click: a hard onset, most
of its energy above 1.5 kHz, gone inside 90 ms, no pitch. That is the clap
detector's shape test with a tighter window and a snap profile — higher band,
faster decay, short refractory — so the two stay separate.

One snap is one event. Holding the fingers up adds nothing here; that is the
optional confirm, and "jarvis, snap" is the voice path.
"""

from __future__ import annotations

import time
from collections import deque

import numpy as np

SR = 16000
BLOCK = 160                     # 10 ms
REFRACTORY = 0.22
MIN_RMS = 0.012
BAND = 0.34                     # share of energy that must sit in the high band


class SnapDetector:
    def __init__(self, on_snap=None):
        self.on_snap = on_snap
        self.quiet = deque(maxlen=5)          # the 50 ms before an onset
        self.last = 0.0
        self.count = 0
        self.energy = 0.0
        self.enabled = True
        self.rejected = 0

    def feed(self, block, now: float | None = None) -> bool:
        """One 10 ms block of audio samples. True when this block completes a snap."""
        now = time.monotonic() if now is None else now
        x = np.asarray(block, np.float32).reshape(-1)
        if x.size < 8:
            return False
        if x.dtype.kind in "iu":
            x = x / 32768.0
        rms = float(np.sqrt(np.mean(x * x)) + 1e-9)
        high = x[1:] - x[:-1]                        # pre-emphasis keeps the top band
        hi_rms = float(np.sqrt(np.mean(high * high)) + 1e-9)
        quiet = float(np.median(self.quiet)) if self.quiet else 0.0
        self.quiet.append(rms)
        self.energy = rms
        if not self.enabled or rms < MIN_RMS or now - self.last < REFRACTORY:
            return False
        if rms <= max(0.03, quiet * 4.5):            # not a hard jump over the room
            self.rejected += 1
            return False
        if hi_rms / rms <= BAND:                     # tonal: a voice, not a click
            self.rejected += 1
            return False
        self.last = now
        self.count += 1
        if self.on_snap:
            self.on_snap()
        return True

    def reset(self) -> None:
        self.quiet.clear()
        self.last = 0.0


def blocks_from_wav(path: str):
    """Yield (block, seconds) from a wav, for tuning the profile on a real recording."""
    import wave
    with wave.open(path, "rb") as f:
        rate, width = f.getframerate(), f.getsampwidth()
        raw = f.readframes(f.getnframes())
    data = np.frombuffer(raw, {1: np.int8, 2: np.int16, 4: np.int32}[width]).astype(np.float32)
    data /= float(2 ** (8 * width - 1))
    data = data[:: max(1, rate // SR)]
    for i in range(0, len(data), BLOCK):
        yield data[i:i + BLOCK], i / SR
