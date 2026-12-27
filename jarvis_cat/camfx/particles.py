"""Particle emitters: dust, embers, sparks, bubbles, confetti, snow, leaves, smoke.

One flat float array per property, stepped with numpy, capped hard so a runaway
spec cannot eat the frame. Drawing uses the soft dab in imgutil; additive for the
things that glow, normal for the things that are lit.
"""

from __future__ import annotations

import numpy as np

from . import imgutil

CAP = 1400

PRESETS = {
    "dust":     dict(colors=((120, 96, 74), (78, 60, 46), (196, 168, 138)), size=(2, 7), life=(0.5, 1.7), speed=(20, 190), gravity=-40.0, additive=False, drag=1.4, jitter=26),
    "ember":    dict(colors=((255, 196, 92), (255, 132, 38), (255, 232, 170)), size=(1, 4), life=(0.4, 1.5), speed=(30, 240), gravity=-90.0, additive=True, drag=0.9, jitter=18),
    "spark":    dict(colors=((190, 232, 255), (255, 255, 255), (120, 190, 255)), size=(1, 3), life=(0.2, 0.6), speed=(120, 460), gravity=120.0, additive=True, drag=2.4, jitter=44),
    "bubble":   dict(colors=((214, 242, 255), (255, 255, 255)), size=(3, 9), life=(1.6, 4.0), speed=(20, 90), gravity=-26.0, additive=False, drag=0.4, jitter=8),
    "confetti": dict(colors=((255, 96, 96), (96, 200, 255), (255, 224, 96), (128, 255, 160), (210, 140, 255)), size=(3, 6), life=(1.2, 2.8), speed=(60, 260), gravity=320.0, additive=False, drag=0.5, jitter=60),
    "snow":     dict(colors=((255, 255, 255), (232, 244, 255)), size=(1, 4), life=(2.0, 5.0), speed=(10, 60), gravity=-6.0, additive=False, drag=0.3, jitter=10),
    "leaf":     dict(colors=((196, 120, 40), (150, 90, 30), (220, 170, 70)), size=(3, 7), life=(2.0, 4.5), speed=(30, 110), gravity=90.0, additive=False, drag=0.7, jitter=30),
    "smoke":    dict(colors=((150, 150, 150), (200, 200, 200), (90, 90, 90)), size=(10, 26), life=(1.0, 2.6), speed=(10, 70), gravity=-30.0, additive=False, drag=0.8, jitter=12),
}


class Emitter:
    """A live emitter. origin is (x, y) in pixels, or None for a random spread."""

    def __init__(self, kind: str = "dust", origin=None, seed: int = 0, width: int = 1280, height: int = 720):
        self.kind = kind if kind in PRESETS else "dust"
        self.cfg = PRESETS[self.kind]
        self.rng = np.random.default_rng(seed)
        self.origin = origin
        self.w, self.h = width, height
        self.n = 0
        self.cap = CAP
        self.x = np.zeros(0, np.float32)
        self.y = np.zeros(0, np.float32)
        self.vx = np.zeros(0, np.float32)
        self.vy = np.zeros(0, np.float32)
        self.life = np.zeros(0, np.float32)
        self.age = np.zeros(0, np.float32)
        self.size = np.zeros(0, np.float32)
        self.col = np.zeros((0, 3), np.float32)

    def _spawn(self, count: int, origin, spread: float) -> None:
        count = int(min(count, self.cap - self.n))
        if count <= 0:
            return
        if origin is None:
            ox = self.rng.uniform(0, self.w, count)
            oy = self.rng.uniform(0, self.h, count)
        else:
            ox = np.full(count, float(origin[0])) + self.rng.normal(0, spread * 0.5, count)
            oy = np.full(count, float(origin[1])) + self.rng.normal(0, spread * 0.5, count)
        speed = self.rng.uniform(self.cfg["speed"][0], self.cfg["speed"][1], count)
        ang = self.rng.uniform(-np.pi, np.pi, count)
        if self.kind in ("dust", "ember", "smoke"):
            ang = ang * 0.55 + np.pi * 0.5                 # mostly upward-out, not a ring
        vx = np.cos(ang) * speed
        vy = np.sin(ang) * speed * (0.45 if self.kind in ("dust", "ember") else 1.0)
        if self.kind in ("ember", "spark"):
            vy -= self.rng.uniform(0, 90, count)
        life = self.rng.uniform(self.cfg["life"][0], self.cfg["life"][1], count)
        size = self.rng.uniform(self.cfg["size"][0], self.cfg["size"][1], count)
        palette = np.array(self.cfg["colors"], np.float32)
        col = palette[self.rng.integers(0, len(palette), count)]
        self.x = np.concatenate([self.x, ox.astype(np.float32)])
        self.y = np.concatenate([self.y, oy.astype(np.float32)])
        self.vx = np.concatenate([self.vx, vx.astype(np.float32)])
        self.vy = np.concatenate([self.vy, vy.astype(np.float32)])
        self.life = np.concatenate([self.life, life.astype(np.float32)])
        self.age = np.concatenate([self.age, np.zeros(count, np.float32)])
        self.size = np.concatenate([self.size, size.astype(np.float32)])
        self.col = np.concatenate([self.col, col])
        self.n += count

    def step(self, dt: float, rate: float, origin=None, spread: float = 60.0) -> None:
        dt = float(max(1e-3, min(dt, 0.2)))
        self._spawn(rate * dt, origin, spread)
        if not self.n:
            return
        drag = float(self.cfg["drag"])
        self.vx *= max(0.0, 1.0 - drag * dt)
        self.vy *= max(0.0, 1.0 - drag * dt)
        self.vy += self.cfg["gravity"] * dt
        j = float(self.cfg["jitter"])
        self.vx += self.rng.normal(0, j, self.n) * dt * 6
        self.vy += self.rng.normal(0, j, self.n) * dt * 6
        self.x += self.vx * dt
        self.y += self.vy * dt
        self.age += dt
        dead = (self.age >= self.life) | (self.y > self.h + 40) | (self.y < -60)
        if dead.any():
            keep = ~dead
            for name in ("x", "y", "vx", "vy", "life", "age", "size"):
                setattr(self, name, getattr(self, name)[keep])
            self.col = self.col[keep]
            self.n = int(keep.sum())

    def draw(self, frame: np.ndarray, additive: bool = True) -> None:
        if not self.n:
            return
        fade = np.clip(1.0 - (self.age / np.maximum(self.life, 1e-3)), 0.0, 1.0) ** 0.8
        for i in range(self.n):
            a = float(fade[i])
            if a < 0.02:
                continue
            imgutil.stamp_round(frame, float(self.x[i]), float(self.y[i]), float(self.size[i]),
                                self.col[i], a * 0.85, additive=additive)


class ParticleField:
    """All emitters of one layer, so a spec can stack dust and embers in one window."""

    def __init__(self, width: int = 1280, height: int = 720):
        self.w, self.h = width, height
        self.emitters: list = []

    def add(self, kind: str, seed: int, origin=None) -> Emitter:
        e = Emitter(kind, origin, seed, self.w, self.h)
        self.emitters.append(e)
        return e

    @property
    def count(self) -> int:
        return sum(e.n for e in self.emitters)

    def step(self, dt: float, rate: float, origin=None, spread: float = 60.0) -> None:
        for e in self.emitters:
            e.step(dt, rate / max(1, len(self.emitters)), origin, spread)

    def draw(self, frame: np.ndarray, additive: bool = True) -> None:
        for e in self.emitters:
            e.draw(frame, additive)
