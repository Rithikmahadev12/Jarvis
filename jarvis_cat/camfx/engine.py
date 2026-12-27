"""Per-frame build: camera frame in, effect applied, virtual-camera frame out.

The engine is the only thing that knows the order of operations, so the effect
spec never has to. Person removal happens inside the layer stack (a mask layer
pulls pixels from the clean plate), which keeps dust and embers above the hole
instead of under it.

A clean plate is captured for a moment after arming: the empty room behind you.
Without one, removal falls back to a blurred copy of the frame.
"""

from __future__ import annotations

import threading
import time

import numpy as np

from . import imgutil, masks, vcam
from .effect import Effect

W, H = 1280, 720
PLATE_FRAMES = 18


class Engine:
    def __init__(self, size: tuple = (W, H), sink=None):
        self.w, self.h = size
        self.mask = masks.PersonMask(*size)
        self.sink = sink or vcam.FakeSink(*size)
        self.effect: Effect | None = None
        self.route = "idle"
        self.plate_left = 0
        self.prev_frame: np.ndarray | None = None
        self.on_preview = None
        self.lock = threading.Lock()
        self.stats = {"ms": 0.0, "frames": 0, "sent": 0, "error": ""}
        self._t0 = 0.0

    # ── lifecycle ─────────────────────────────────────────────────────────────

    def capture_plate(self, frames: int = PLATE_FRAMES) -> None:
        self.plate_left = max(1, int(frames))
        self.mask.clear_plate()

    def load(self, spec, seed: int | None = None) -> Effect:
        effect = Effect(spec, (self.w, self.h), seed or (int(time.time() * 1000) & 0xFFFF))
        effect.problems = []
        self.effect = effect
        self._t0 = time.monotonic()
        return effect

    def unload(self) -> None:
        self.effect = None
        self.route = "idle"

    def close(self) -> None:
        try:
            self.sink.close()
        except Exception:
            pass

    # ── frame path ────────────────────────────────────────────────────────────

    def frame(self, frame: np.ndarray) -> np.ndarray:
        """Called on the capture thread for every frame. Always returns a frame."""
        started = time.perf_counter()
        try:
            if frame.shape[1] != self.w or frame.shape[0] != self.h:
                frame = imgutil.resize(frame, (self.w, self.h))
            if self.plate_left > 0:
                self.mask.add_plate(frame)
                self.plate_left -= 1
            self.prev_frame = frame
            out = frame
            effect = self.effect
            if effect is not None and self.route in ("live", "preview"):
                t = time.monotonic() - self._t0
                person = self.mask.compute(frame)
                hand = self.mask.hand(frame)
                cache = {}

                def behind():
                    if "f" not in cache:
                        cache["f"] = masks.fill_behind(frame, person, self.mask.plate)
                    return cache["f"]

                ctx = {"person": person, "hand": hand, "behind_fn": behind,
                       "hand_point": hand_point(hand)}
                out = effect.render(frame, t, 1.0 / max(1.0, 30.0), ctx)
                if effect.remove is not None and effect.remove.max() > 0.004:
                    imgutil.alpha_over(out, behind(), effect.remove)
                out = _apply_shrink(out, frame, person, effect.shrink, behind)
            if self.route == "preview" and self.sink.send(frame):
                self.stats["sent"] += 1             # the call keeps the plain camera
            self._deliver(out)
            self.stats["frames"] += 1
        except Exception as exc:
            self.stats["error"] = f"{type(exc).__name__}: {exc}"
            self._deliver(frame)
        self.stats["ms"] = (time.perf_counter() - started) * 1000.0
        return self.prev_frame if self.prev_frame is not None else frame

    def _deliver(self, frame: np.ndarray) -> None:
        if self.route == "preview":
            if self.on_preview:
                self.on_preview(frame)
            return
        if self.on_preview:
            self.on_preview(frame)              # the panel shows live video too
        if self.route == "live" and self.sink.send(frame):
            self.stats["sent"] += 1


def hand_point(mask: np.ndarray):
    """Centre of the strongest hand-ish blob, if there is one."""
    if mask is None or mask.size == 0 or mask.max() < 0.4:
        return None
    col = imgutil.box_blur(mask.sum(axis=0)[None, :], 8)[0]
    x = int(np.argmax(col))
    rows = np.where(mask[:, max(0, x - 24):x + 24].sum(axis=1) > 1.2)[0]
    if not len(rows):
        return None
    return (float(x), float(rows.min()) + 10.0)


def _apply_shrink(out: np.ndarray, frame: np.ndarray, person: np.ndarray, shrink: float, behind) -> np.ndarray:
    """Pull the person's cut-out toward the feet, for effects that miniaturise them."""
    if shrink >= 0.995 or person is None:
        return out
    ys, xs = np.where(person > 0.35)
    if not len(ys):
        return out
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
    cut = (frame[y0:y1, x0:x1].astype(np.float32) * person[y0:y1, x0:x1][..., None]).astype(np.uint8)
    th, tw = max(4, int((y1 - y0) * shrink)), max(4, int((x1 - x0) * shrink))
    if th >= out.shape[0] or tw >= out.shape[1]:
        return out
    small = imgutil.resize(cut, (tw, th))
    sal = imgutil.resize_mask(person[y0:y1, x0:x1], (tw, th))
    px = max(0, min(out.shape[1] - tw, int((x0 + x1) / 2 - tw / 2)))
    py = max(0, min(out.shape[0] - th, y1 - th))
    base = behind().copy()
    patch = np.zeros_like(base)
    patch[py:py + th, px:px + tw] = small
    alpha = np.zeros((out.shape[0], out.shape[1]), np.float32)
    alpha[py:py + th, px:px + tw] = sal
    imgutil.alpha_over(base, patch, alpha)
    return base
