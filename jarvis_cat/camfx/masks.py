"""Who is in frame: the person mask, a hand hint, and the clean plate behind them.

Without a learned model (no download, no ONNX in the effect path) the mask is
difference against a clean plate of the empty room, which is the shot the mode
asks for before it starts. That is exact where the plate exists and degrades to a
soft centre blob where it does not — and the blob is the whole fallback, so a
missing plate never stops the camera.

Mask work runs at 320x180 and is scaled up only where it is composited.
"""

from __future__ import annotations

import numpy as np

from . import imgutil

SMALL_W, SMALL_H = 320, 180


class PersonMask:
    """Plate-difference segmentation with a centre-blob fallback and a little hysteresis."""

    def __init__(self, width: int = 1280, height: int = 720):
        self.w, self.h = width, height
        self.plate: np.ndarray | None = None
        self.plate_frames = 0
        self.prev: np.ndarray | None = None
        self.threshold = 0.16
        self.strength = 1.0

    def add_plate(self, frame: np.ndarray) -> bool:
        """Average a few empty-room frames; returns True once the plate is usable."""
        small = imgutil.resize(frame, (SMALL_W, SMALL_H)).astype(np.float32)
        if self.plate is None:
            self.plate = small
        else:
            self.plate = self.plate * 0.7 + small * 0.3
        self.plate_frames += 1
        return self.plate_frames >= 6

    def clear_plate(self) -> None:
        self.plate = None
        self.plate_frames = 0
        self.prev = None

    def _blob(self) -> np.ndarray:
        yy = (np.linspace(-1, 1, SMALL_H) ** 2)[:, None]
        xx = (np.linspace(-1.4, 1.4, SMALL_W) ** 2)[None, :]
        return np.clip(1.25 - (yy * 1.1 + xx * 0.8), 0.0, 1.0).astype(np.float32)

    def compute(self, frame: np.ndarray) -> np.ndarray:
        """HxW float 0..1 at full size."""
        if self.plate is None:
            return imgutil.resize_mask(self._blob(), (self.w, self.h)) * self.strength
        small = imgutil.resize(frame, (SMALL_W, SMALL_H)).astype(np.float32)
        diff = np.abs(small - self.plate).max(axis=2) / 255.0
        diff = imgutil.box_blur(diff, 1)
        m = np.clip((diff - self.threshold) / 0.22, 0.0, 1.0)
        m = _close(m)
        if self.prev is not None:
            m = np.maximum(m, self.prev * 0.55)          # hysteresis: brief dropouts keep the hole
        self.prev = m
        return imgutil.resize_mask(m, (self.w, self.h)) * self.strength

    def hand(self, frame: np.ndarray) -> np.ndarray:
        """Very rough hand hint: skin-ish pixels in the upper half, blurred. Enough to aim a gauntlet."""
        small = imgutil.resize(frame, (SMALL_W, SMALL_H)).astype(np.float32)
        r, g, b = small[..., 0], small[..., 1], small[..., 2]
        mx = small.max(axis=2)
        mn = small.min(axis=2)
        skin = ((r > 60) & (r > g * 1.12) & (g > b * 0.85) & ((mx - mn) > 18) & (r < 250)).astype(np.float32)
        skin[: SMALL_H // 3] = 0
        skin = imgutil.box_blur(skin, 2)
        return imgutil.resize_mask(np.clip(skin, 0, 1), (self.w, self.h))


def _close(m: np.ndarray, rounds: int = 1) -> np.ndarray:
    """3x3 max then min, on a small mask, to bridge speckle."""
    out = m
    for _ in range(rounds):
        p = np.pad(out, 1, mode="edge")
        out = np.maximum.reduce([p[1:-1, 1:-1], p[:-2, 1:-1], p[2:, 1:-1], p[1:-1, :-2], p[1:-1, 2:]])
    for _ in range(rounds):
        p = np.pad(out, 1, mode="edge")
        out = np.minimum.reduce([p[1:-1, 1:-1], p[:-2, 1:-1], p[2:, 1:-1], p[1:-1, :-2], p[1:-1, 2:]])
    return out


def fill_behind(frame: np.ndarray, mask: np.ndarray, plate: np.ndarray | None) -> np.ndarray:
    """Pixels to show where the person is being taken away: the plate, else a blurred room."""
    if plate is not None:
        behind = imgutil.resize(plate, (frame.shape[1], frame.shape[0])).astype(np.uint8)
    else:
        behind = imgutil.box_blur(frame, 9)
    return imgutil.alpha_over(behind.copy(), frame, mask)
