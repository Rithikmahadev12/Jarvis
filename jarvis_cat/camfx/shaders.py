"""Screen-wide looks that do not need art: glitch, VHS, thermal, invert, ripple, and friends.

Every shader takes a uint8 RGB frame, a 0..1 strength and an optional mask, and
returns a new frame. They are written to stay cheap at 720p — row and column
slices, lookups and channel maths, no per-pixel Python.
"""

from __future__ import annotations

import numpy as np

from . import imgutil


def _mix(a: np.ndarray, b: np.ndarray, k: float) -> np.ndarray:
    if k <= 0:
        return a
    if k >= 1:
        return b
    return (a.astype(np.float32) * (1 - k) + b.astype(np.float32) * k).astype(np.uint8)


def _apply_to_mask(base: np.ndarray, look: np.ndarray, mask) -> np.ndarray:
    if mask is None:
        return look
    return _mix(base, look, 1.0).copy() if mask is None else \
        (base.astype(np.float32) * (1 - mask[..., None]) + look.astype(np.float32) * mask[..., None]).astype(np.uint8)


def glitch(frame: np.ndarray, strength: float, mask=None, rng: np.random.Generator | None = None) -> np.ndarray:
    """Horizontal band displacement with a channel split. The digital-teleport look."""
    rng = rng or np.random.default_rng()
    out = frame.copy()
    h, w = out.shape[:2]
    bands = int(4 + 14 * strength)
    for _ in range(bands):
        y0 = int(rng.integers(0, h))
        band_h = int(rng.integers(3, max(4, int(h * 0.09 * (0.4 + strength)))))
        shift = int(rng.normal(0, w * 0.09 * strength))
        out[y0:y0 + band_h] = np.roll(out[y0:y0 + band_h], shift, axis=1)
    split = int(1 + 12 * strength)
    if split:
        out[..., 0] = np.roll(out[..., 0], split, axis=1)
        out[..., 2] = np.roll(out[..., 2], -split, axis=1)
    if strength > 0.55:
        for _ in range(int(6 * strength)):
            y = int(rng.integers(0, h - 1))
            out[y:y + int(rng.integers(1, 4))] = 235
    return _apply_to_mask(frame, out, mask)


def vhs(frame: np.ndarray, strength: float, mask=None, rng=None) -> np.ndarray:
    """Glitch plus scanlines, chroma bleed and a warm tape cast."""
    out = glitch(frame, 0.55 * strength, None, rng).astype(np.float32)
    h, w = out.shape[:2]
    lines = np.ones((h, 1), np.float32)
    lines[::3] = 0.82
    out *= lines[..., None] if False else 1.0
    out *= (1.0 - (1.0 - lines)[..., None] * strength)[:, :, :]
    bleed = imgutil.box_blur(out[..., 1], 2)
    out[..., 1] = out[..., 1] * (1 - 0.5 * strength) + bleed * 0.5 * strength
    out[..., 0] *= 1.0 + 0.06 * strength
    out[..., 2] *= 1.0 - 0.08 * strength
    wob = (np.sin(np.linspace(0, 9, h)) * 2.5 * strength).astype(np.int32)
    rows = np.arange(h)
    shifted = np.empty_like(out)
    for y in range(h):
        shifted[y] = np.roll(out[y], int(wob[y]), axis=0)
    return _apply_to_mask(frame, np.clip(shifted, 0, 255).astype(np.uint8), mask)


def thermal(frame: np.ndarray, strength: float, mask=None, **_) -> np.ndarray:
    lum = (0.299 * frame[..., 0] + 0.587 * frame[..., 1] + 0.114 * frame[..., 2]) / 255.0
    r = np.clip(lum * 2.4, 0, 1)[..., None]
    g = np.clip((lum - 0.35) * 2.2, 0, 1)[..., None]
    b = np.clip((0.62 - lum) * 1.8, 0, 1)[..., None]
    look = np.concatenate([r * 255, g * 255, b * 255], axis=2).astype(np.uint8)
    return _apply_to_mask(frame, _mix(frame, look, 1.0), mask if mask is not None else None) if strength >= 0.99 else \
        _mix(frame, _apply_to_mask(frame, look, mask), strength)


def invert(frame: np.ndarray, strength: float, mask=None, **_) -> np.ndarray:
    return _mix(frame, _apply_to_mask(frame, 255 - frame, mask), strength)


def rgb_split(frame: np.ndarray, strength: float, mask=None, **_) -> np.ndarray:
    d = int(2 + 16 * strength)
    out = frame.copy()
    out[..., 0] = np.roll(out[..., 0], d, axis=1)
    out[..., 2] = np.roll(out[..., 2], -d, axis=1)
    return _apply_to_mask(frame, out, mask)


def ripple(frame: np.ndarray, strength: float, mask=None, **_) -> np.ndarray:
    h, w = frame.shape[:2]
    amp = 10 * strength
    y = np.arange(h)[:, None]
    xs = (np.arange(w)[None, :] + np.sin(y / 26.0) * amp).astype(np.int32) % w
    out = frame[np.arange(h)[:, None], xs]
    return _apply_to_mask(frame, out.astype(np.uint8), mask)


def pixelate(frame: np.ndarray, strength: float, mask=None, **_) -> np.ndarray:
    h, w = frame.shape[:2]
    cell = max(2, int(2 + 22 * strength))
    small = imgutil.resize(frame, (max(2, w // cell), max(2, h // cell)))
    out = imgutil.resize(small, (w, h))
    return _apply_to_mask(frame, out, mask)


def bleach(frame: np.ndarray, strength: float, mask=None, **_) -> np.ndarray:
    lum = (0.299 * frame[..., 0] + 0.587 * frame[..., 1] + 0.114 * frame[..., 2])[..., None]
    hot = np.clip(lum * 1.35 + 28, 0, 255)
    look = np.repeat(hot, 3, axis=2).astype(np.uint8)
    return _mix(frame, _apply_to_mask(frame, look, mask), strength)


def vignette(frame: np.ndarray, strength: float, mask=None, **_) -> np.ndarray:
    h, w = frame.shape[:2]
    yy = (np.linspace(-1, 1, h) ** 2)[:, None]
    xx = (np.linspace(-1, 1, w) ** 2)[None, :]
    d = np.clip((yy + xx) * 0.9, 0, 1)
    out = (frame.astype(np.float32) * (1 - d[..., None] * strength * 0.9)).astype(np.uint8)
    return _apply_to_mask(frame, out, mask)


REGISTRY = {"glitch": glitch, "vhs": vhs, "thermal": thermal, "invert": invert,
            "ripple": ripple, "rgb_split": rgb_split, "pixelate": pixelate,
            "bleach": bleach, "vignette": vignette}


def apply(name: str, frame: np.ndarray, strength: float, mask=None, rng=None) -> np.ndarray:
    fn = REGISTRY.get(name)
    if fn is None or strength <= 0.001:
        return frame
    return fn(frame, min(1.0, float(strength)), mask, rng=rng) if name in ("glitch", "vhs") \
        else fn(frame, min(1.0, float(strength)), mask)
