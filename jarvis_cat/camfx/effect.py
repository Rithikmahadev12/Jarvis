"""Turning a spec into moving pixels: the layers, in order, at time t.

A compiled effect owns its particle emitters and its asset cache. render() is the
only entry point and it never raises: a layer that fails is recorded once and
skipped for the rest of the run, so one bad asset cannot kill a live call.
"""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np

from . import imgutil, particles, shaders
from .schema import EffectSpec, Layer


class Effect:
    """A spec ready to render. One instance per run; do not reuse after it ends."""

    def __init__(self, spec: EffectSpec, size: tuple, seed: int = 0):
        self.spec = spec
        self.w, self.h = size
        self.seed = seed
        self.rng = np.random.default_rng(seed or int(time.time()))
        self.assets: dict = {}
        self.emitters: dict = {}
        self.noise = imgutil.noise_field(self.h, self.w, 8, seed or 7)
        self.failed: set = set()
        self.sounds: list = []
        self.t = 0.0
        self.last = 0.0
        self._fired: set = set()
        yy = (np.linspace(-1, 1, self.h) ** 2)[:, None]
        xx = (np.linspace(-1.3, 1.3, self.w) ** 2)[None, :]
        self._oval = np.clip(1.2 - (yy * 1.2 + xx * 0.7), 0, 1).astype(np.float32)

    # ── assets ───────────────────────────────────────────────────────────────

    def _asset(self, rel: str):
        if rel in self.assets:
            return self.assets[rel]
        path = (self.spec.folder or Path(".")) / rel
        try:
            from PIL import Image
            self.assets[rel] = np.asarray(Image.open(path).convert("RGBA")).astype(np.uint8)
        except Exception:
            self.assets[rel] = None
        return self.assets[rel]

    def _text_art(self, text: str, size: int, color):
        key = ("txt", text, int(size), tuple(color))
        if key in self.assets:
            return self.assets[key]
        art = None
        try:
            from PIL import Image, ImageDraw, ImageFont
            font = None
            for name in ("segoeui.ttf", "arialbd.ttf", "arial.ttf", "DejaVuSans-Bold.ttf"):
                try:
                    font = ImageFont.truetype(name, int(size))
                    break
                except Exception:
                    continue
            font = font or ImageFont.load_default()
            box = ImageDraw.Draw(Image.new("RGBA", (4, 4))).textbbox((0, 0), text, font=font)
            canvas = Image.new("RGBA", (max(2, box[2] + 10), max(2, box[3] + 10)), (0, 0, 0, 0))
            ImageDraw.Draw(canvas).text((5, 3), text, font=font, fill=tuple(color) + (255,))
            art = np.asarray(canvas).astype(np.uint8)
        except Exception:
            art = None
        self.assets[key] = art
        return art

    # ── placement and blending ───────────────────────────────────────────────

    def _blend(self, frame: np.ndarray, layer: np.ndarray, alpha: np.ndarray, mode: str) -> None:
        if mode == "add":
            imgutil.alpha_over(frame, layer, alpha, additive=True)
            return
        if mode in ("screen", "multiply"):
            base = frame.astype(np.float32) / 255.0
            top = layer.astype(np.float32) / 255.0
            out = (1 - (1 - base) * (1 - top)) if mode == "screen" else (base * top)
            imgutil.alpha_over(frame, np.clip(out * 255.0, 0, 255).astype(np.uint8), alpha)
            return
        imgutil.alpha_over(frame, layer, alpha)

    def _place(self, art: np.ndarray, anchor: str, scale: float, dx: float, dy: float, restrict):
        """Scale and position one RGBA layer. Returns full-frame (rgb, alpha)."""
        ah, aw = art.shape[:2]
        if not aw or not ah:
            return None, None
        if anchor == "full":
            tw, th = self.w, self.h
        else:
            th = max(2, int(self.h * max(0.05, float(scale))))
            tw = max(1, int(aw * th / ah))
        rgb = imgutil.resize(art[..., :3], (tw, th))
        sal = np.clip(imgutil.resize_mask(art[..., 3].astype(np.float32) / 255.0, (tw, th)), 0, 1)
        if restrict is not None:
            sal = sal * np.clip(imgutil.resize_mask(restrict, (tw, th)) * 1.7, 0, 1)
        cx = int(self.w * (0.5 + float(dx)) - tw / 2)
        if anchor == "feet":
            cy = int(self.h * (0.99 + float(dy)) - th)
        elif anchor in ("head", "top"):
            cy = int(self.h * (0.10 + float(dy)))
        elif anchor == "torso":
            cy = int(self.h * (0.34 + float(dy)) - th / 2)
        else:
            cy = int(self.h * (0.5 + float(dy)) - th / 2)
        x1, y1 = min(self.w, cx + tw), min(self.h, cy + th)
        sx, sy = max(0, -cx), max(0, -cy)
        x0c, y0c = max(0, cx), max(0, cy)
        if x1 <= x0c or y1 <= y0c:
            return None, None
        patch = rgb[sy:sy + y1 - y0c, sx:sx + x1 - x0c]
        pa = sal[sy:sy + y1 - y0c, sx:sx + x1 - x0c]
        canvas = np.zeros((self.h, self.w, 3), np.uint8)
        alpha = np.zeros((self.h, self.w), np.float32)
        canvas[y0c:y1, x0c:x1] = patch
        alpha[y0c:y1, x0c:x1] = pa
        return canvas, alpha

    # ── layer kinds ───────────────────────────────────────────────────────────

    def _image(self, layer: Layer, frame: np.ndarray, t: float, ctx: dict) -> None:
        art = self._asset(str(layer.fields.get("asset")))
        if art is None:
            return
        alpha = layer.alpha_at(t)
        if alpha <= 0.004:
            return
        restrict = {"person": ctx.get("person"), "hand": ctx.get("hand"), "oval": self._oval}.get(
            str(layer.fields.get("mask", "none")))
        rgb, sal = self._place(art, str(layer.fields.get("anchor", "center")), layer.at(t, "scale", 1.0),
                               layer.at(t, "x", 0.0), layer.at(t, "y", 0.0), restrict)
        if rgb is not None:
            self._blend(frame, rgb, np.clip(sal * alpha, 0, 1), str(layer.fields.get("blend", "over")))

    def _origin(self, name: str, ctx: dict):
        if name == "hand" and ctx.get("hand_point"):
            return tuple(ctx["hand_point"])
        spots = {"feet": (0.5, 0.96), "center": (0.5, 0.55), "head": (0.5, 0.12), "torso": (0.5, 0.42)}
        spot = spots.get(name)
        return (spot[0] * self.w, spot[1] * self.h) if spot else None

    def _particles(self, layer: Layer, frame: np.ndarray, t: float, dt: float, ctx: dict) -> None:
        kind = str(layer.fields.get("emitter", "dust"))
        field = self.emitters.get(id(layer))
        if field is None:
            field = particles.ParticleField(self.w, self.h)
            field.add(kind, self.seed + int(layer.start * 100))
            self.emitters[id(layer)] = field
        origin = self._origin(str(layer.fields.get("origin", "feet")), ctx)
        rate = float(layer.at(t, "speed", 180.0)) * 0.6
        spread = float(layer.fields.get("spread", 70.0))
        if 0 < t - layer.start < 0.25:
            field.step(max(dt, 0.05), rate * 2.2, origin, spread)      # a burst on entry
        field.step(dt, rate, origin, spread)
        work = frame.copy()
        field.draw(work, additive=bool(layer.fields.get("additive", kind in ("ember", "spark", "dust"))))
        a = layer.alpha_at(t) * 0.95
        if a > 0.004:
            imgutil.alpha_over(frame, work, np.full((self.h, self.w), a, np.float32))

    def _shader(self, layer: Layer, frame: np.ndarray, t: float, ctx: dict) -> None:
        strength = float(layer.at(t, "strength", 0.5)) * layer.alpha_at(t)
        if strength <= 0.004:
            return
        region = str(layer.fields.get("region", "full"))
        mask = None if region == "full" else ctx.get(region)
        frame[...] = shaders.apply(str(layer.fields.get("name", "glitch")), frame, strength, mask, self.rng)

    def _mask(self, layer: Layer, frame: np.ndarray, t: float, ctx: dict) -> None:
        person = ctx.get("person")
        amount = float(np.clip(layer.at(t, "amount", 1.0), 0.0, 1.0)) * layer.alpha_at(t)
        if person is None:
            return
        mode = str(layer.fields.get("mode", "remove"))
        if mode in ("remove", "reveal"):
            if amount <= 0.002:
                return
            grain = imgutil.dissolve_threshold(self.noise, amount)
            solid = float(np.clip(amount * 1.2, 0, 1))
            # the grain only fills the gap the solid pass has not covered, so a finished
            # removal is a clean hole and the speckle lives in the middle of the wipe
            if mode == "remove":
                cut = person * np.clip(solid + grain * (1 - solid) * 0.9, 0, 1)
            else:
                cut = person * np.clip((1 - solid) + grain * solid * 0.6, 0, 1)
            ctx["remove"] = np.maximum(ctx["remove"], np.clip(cut, 0, 1))
            return
        edge = None
        if mode in ("glow", "outline"):
            inner = imgutil.resize_mask(imgutil.resize_mask(person, (320, 180)), (self.w, self.h))
            edge = np.clip(person - inner * 0.85, 0, 1)
        if mode == "glow" and edge is not None:
            glow = np.dstack([edge * 255, edge * 200, edge * 110]).astype(np.uint8)
            imgutil.alpha_over(frame, glow, np.clip(edge * amount * 1.8, 0, 1), additive=True)
        elif mode == "outline" and edge is not None:
            line = np.dstack([edge * 235, edge * 240, edge * 255]).astype(np.uint8)
            imgutil.alpha_over(frame, line, np.clip(edge * amount, 0, 1))
        elif mode == "shrink":
            ctx["shrink"] = 1.0 - 0.72 * amount

    def _text(self, layer: Layer, frame: np.ndarray, t: float) -> None:
        a = layer.alpha_at(t)
        if a <= 0.004:
            return
        art = self._text_art(str(layer.fields.get("text", "")), int(layer.fields.get("size", 44)),
                             layer.fields.get("color", (255, 255, 255)))
        if art is None:
            return
        rgb, sal = self._place(art, "center", 1.0, layer.fields.get("x", 0.0), layer.fields.get("y", 0.0), None)
        if rgb is not None:
            imgutil.alpha_over(frame, rgb, np.clip(sal * a, 0, 1))

    def _flash(self, layer: Layer, frame: np.ndarray, t: float) -> None:
        a = layer.alpha_at(t) * float(layer.at(t, "strength", 1.0))
        if a <= 0.004:
            return
        col = np.array(layer.fields.get("color", (255, 255, 255)), np.float32)
        frame[...] = np.clip(frame.astype(np.float32) * (1 - a) + col[None, None, :] * a, 0, 255).astype(np.uint8)

    # ── public ────────────────────────────────────────────────────────────────

    def step_sounds(self) -> list:
        """Sound layers whose start the clock has just passed: [(path, gain)]."""
        out = []
        for layer in self.spec.layers:
            if layer.type == "sound" and id(layer) not in self._fired and self.t >= layer.start:
                self._fired.add(id(layer))
                out.append(((self.spec.folder or Path(".")) / str(layer.fields.get("asset")),
                            float(layer.fields.get("gain", 0.8))))
        return out

    def render(self, frame: np.ndarray, t: float, dt: float, ctx: dict | None = None) -> np.ndarray:
        self.last, self.t = self.t, float(t)
        dt = max(1e-3, min(0.2, float(dt)))
        ctx = dict(ctx or {})
        ctx["remove"] = ctx.get("remove")
        if ctx["remove"] is None:
            ctx["remove"] = np.zeros((self.h, self.w), np.float32)
        out = frame.copy()
        for layer in self.spec.layers:
            if layer.type == "sound" or id(layer) in self.failed or layer.start > self.t:
                continue
            # a mask keeps its last state after its window closes, so "gone" stays gone
            if layer.end < self.t and layer.type != "mask":
                continue
            lt = min(self.t, layer.end)
            try:
                if layer.type == "mask":
                    self._mask(layer, out, lt, ctx)
                elif layer.type == "shader":
                    self._shader(layer, out, lt, ctx)
                elif layer.type == "image":
                    self._image(layer, out, lt, ctx)
                elif layer.type == "particles":
                    self._particles(layer, out, lt, dt, ctx)
                elif layer.type == "text":
                    self._text(layer, out, lt)
                elif layer.type == "flash":
                    self._flash(layer, out, lt)
            except Exception as exc:                    # one broken layer, never one broken call
                self.failed.add(id(layer))
                self.problems.append(f"{layer.type}: {exc}")
        self.remove = ctx["remove"]
        self.shrink = float(ctx.get("shrink", 1.0))
        return out

    problems: list
    remove = None
    shrink = 1.0

    @property
    def duration(self) -> float:
        return self.spec.duration

    @property
    def finished(self) -> bool:
        return self.t >= self.spec.duration
