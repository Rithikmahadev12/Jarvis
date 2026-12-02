"""Decides when the screen has changed and then gone still. No Qt, no network, no credits."""

from __future__ import annotations

import time
from typing import Callable, Optional

import numpy as np

GRID_W, GRID_H = 64, 36


def _diff(a: np.ndarray, b: np.ndarray) -> float:
    """Mean absolute difference between two grids, 0.0 (identical) to 1.0 (black vs white)."""
    return float(np.abs(a - b).mean()) / 255.0


class SettleDetector:
    """Feed it one small grayscale grid per captured frame.

    feed() returns True exactly once per settled screen: the grid changed, then
    stayed within change_threshold of the previous frame for settle_seconds.
    A screen that looks like the last one reported never fires again, and
    cooldown_seconds spaces out reports so the cat does not nag.
    """

    def __init__(self, change_threshold: float = 0.012, settle_seconds: float = 1.0,
                 cooldown_seconds: float = 20.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.change_threshold = float(change_threshold)
        self.settle_seconds = float(settle_seconds)
        self.cooldown_seconds = float(cooldown_seconds)
        self.clock = clock
        self.reset()

    def reset(self) -> None:
        self.prev: Optional[np.ndarray] = None
        self.last_reported: Optional[np.ndarray] = None
        self.last_change_at = 0.0
        self.last_fire_at = float("-inf")
        self.dirty = False

    def feed(self, grid: np.ndarray) -> bool:
        now = self.clock()
        frame = np.asarray(grid, dtype=np.float32)
        if self.prev is None or frame.shape != self.prev.shape:
            self.prev, self.dirty, self.last_change_at = frame, True, now
            self.last_reported = None
            return False
        moved = _diff(frame, self.prev) > self.change_threshold
        self.prev = frame
        if moved:
            self.dirty, self.last_change_at = True, now
            return False
        if not self.dirty or now - self.last_change_at < self.settle_seconds:
            return False
        if self.last_reported is not None and _diff(frame, self.last_reported) <= self.change_threshold:
            self.dirty = False                       # same screen as the last report
            return False
        if now - self.last_fire_at < self.cooldown_seconds:
            return False                             # stay dirty, fire when the cooldown ends
        self.dirty = False
        self.last_reported = frame
        self.last_fire_at = now
        return True
