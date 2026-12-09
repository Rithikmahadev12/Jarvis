"""The snow itself, with no Qt in it: flakes, wind, drifts, lights and scenery positions.

A Python port of the core of Snowy Desktop (flakes that sway in gusty wind, soft drifts that build
up on the taskbar, slump when too steep, and slowly melt, strings of holiday lights, little trees
and snowmen standing in the drifts). snow_fx.py draws it. Keeping the maths here means it can be
tested without a display.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

COL = 4                     # px per drift column
FLAKE_PX2 = 7000.0          # one flake per this many px² of screen, at density 1.0
MAX_FLAKES = 520
MELT_PER_S = 0.0006         # fraction of every column's height lost per second
GAIN = 1.1                  # how much height one landing flake adds (px, before spreading)
SLUMP_SLOPE = 1.15          # px of height difference allowed between neighbouring columns
BULB_COLORS = ((255, 70, 70), (255, 190, 60), (90, 220, 110), (80, 170, 255), (210, 110, 255))


@dataclass
class Settings:
    flakes: float = 1.0         # density multiplier
    wind: float = 1.0           # 0 = still air
    drifts: float = 1.0         # 0 = no piling up, 1 = normal, up to 2 = deep banks
    lights: bool = True
    trees: bool = True
    snowmen: bool = True
    scale: float = 1.0          # scenery size
    fps: int = 30

    @classmethod
    def from_cfg(cls, cfg: dict | None) -> "Settings":
        c = cfg or {}
        s = cls()
        for k in ("flakes", "wind", "drifts", "scale"):
            try:
                setattr(s, k, max(0.0, min(3.0, float(c.get(k, getattr(s, k))))))
            except (TypeError, ValueError):
                pass
        for k in ("lights", "trees", "snowmen"):
            if k in c:
                setattr(s, k, bool(c[k]))
        try:
            s.fps = max(10, min(60, int(c.get("fps", s.fps))))
        except (TypeError, ValueError):
            pass
        s.scale = max(0.5, s.scale)
        return s


@dataclass
class Flake:
    x: float
    y: float
    r: float            # radius px
    fall: float         # px/s
    phase: float
    sway: float


@dataclass
class Bulb:
    x: float
    y: float
    rgb: tuple
    phase: float


@dataclass
class Prop:
    kind: str           # "tree" | "snowman"
    x: float
    size: float
    seed: float


@dataclass
class SnowSim:
    width: int
    height: int
    ground_y: float                     # where the taskbar starts (or the screen bottom)
    settings: Settings = field(default_factory=Settings)
    seed: int = 7

    def __post_init__(self) -> None:
        self.rng = random.Random(self.seed)
        self.t = 0.0
        self.cols = max(2, int(self.width // COL) + 2)
        self.drift = [0.0] * self.cols
        self.flakes: list[Flake] = []
        self.bulbs: list[Bulb] = []
        self.props: list[Prop] = []
        self._fill_flakes(initial=True)
        self._build_lights()
        self._build_props()

    # ----- setup --------------------------------------------------------
    def want_flakes(self) -> int:
        n = self.width * self.height / FLAKE_PX2 * self.settings.flakes
        return int(max(0, min(MAX_FLAKES, n)))

    def _new_flake(self, top: bool) -> Flake:
        r = self.rng.choice((1.1, 1.4, 1.8, 2.3, 2.9))
        return Flake(x=self.rng.uniform(-20, self.width + 20),
                     y=-6.0 if top else self.rng.uniform(0, self.ground_y),
                     r=r, fall=28 + r * 17 + self.rng.uniform(-6, 6),
                     phase=self.rng.uniform(0, math.tau), sway=self.rng.uniform(8, 22))

    def _fill_flakes(self, initial: bool = False) -> None:
        want = self.want_flakes()
        while len(self.flakes) < want:
            self.flakes.append(self._new_flake(top=not initial))
        del self.flakes[want:]

    def _build_lights(self) -> None:
        self.bulbs = []
        if not self.settings.lights:
            return
        span, sag, gap = 260.0, 30.0, 27.0
        x0 = 0.0
        while x0 < self.width:
            n = int(span // gap)
            for i in range(1, n):
                u = i / n
                self.bulbs.append(Bulb(
                    x=x0 + u * span, y=2 + 4 * sag * u * (1 - u),
                    rgb=BULB_COLORS[(len(self.bulbs)) % len(BULB_COLORS)],
                    phase=self.rng.uniform(0, math.tau)))
            x0 += span

    def _build_props(self) -> None:
        self.props = []
        r = random.Random(self.seed + 99)       # same spots every time
        s = self.settings.scale
        x = r.uniform(120, 260) * s
        while x < self.width - 80 * s:
            if self.settings.trees and (r.random() < 0.55 or not self.settings.snowmen):
                self.props.append(Prop("tree", x, r.uniform(0.85, 1.2) * s, r.random()))
                x += r.uniform(240, 420) * s
            elif self.settings.snowmen:
                self.props.append(Prop("snowman", x, r.uniform(0.85, 1.15) * s, r.random()))
                x += r.uniform(240, 420) * s
            else:
                break

    def apply(self, settings: Settings) -> None:
        self.settings = settings
        self._fill_flakes()
        self._build_lights()
        self._build_props()
        self.limit_drift()

    # ----- wind ---------------------------------------------------------
    def wind(self, t: float | None = None) -> float:
        t = self.t if t is None else t
        gust = math.sin(t * 0.31) + 0.6 * math.sin(t * 0.77 + 1.3) + 0.35 * math.sin(t * 1.9 + 0.4)
        return 22.0 * self.settings.wind * gust            # px/s sideways

    # ----- drifts -------------------------------------------------------
    def max_depth(self) -> float:
        return 26.0 * self.settings.drifts * max(1.0, self.settings.scale * 0.8)

    def limit_drift(self) -> None:
        cap = self.max_depth()
        for i, h in enumerate(self.drift):
            self.drift[i] = min(h, cap)

    def height_at(self, x: float) -> float:
        i = int(x // COL)
        if i < 0 or i >= self.cols - 1:
            return 0.0
        f = (x - i * COL) / COL
        return self.drift[i] * (1 - f) + self.drift[i + 1] * f

    def _deposit(self, x: float, amount: float) -> None:
        c = int(x // COL)
        for off, w in ((-3, .05), (-2, .12), (-1, .22), (0, .22), (1, .22), (2, .12), (3, .05)):
            j = c + off
            if 0 <= j < self.cols:
                self.drift[j] += amount * w

    def _relax(self, dt: float) -> None:
        d, cap = self.drift, self.max_depth()
        for _ in range(2):
            for i in range(self.cols - 1):
                diff = d[i] - d[i + 1]
                if abs(diff) > SLUMP_SLOPE:
                    move = (abs(diff) - SLUMP_SLOPE) * 0.35
                    if diff > 0:
                        d[i] -= move
                        d[i + 1] += move
                    else:
                        d[i] += move
                        d[i + 1] -= move
        melt = 1.0 - MELT_PER_S * dt
        for i in range(self.cols):
            d[i] = min(cap, max(0.0, d[i] * melt - 0.00005))

    # ----- the mouse ----------------------------------------------------
    def disturb(self, x: float, y: float, radius: float = 34.0) -> None:
        """The pointer sweeps through: shoves snow out of the drift and flings nearby flakes."""
        if y > self.ground_y + 10:
            return
        lo, hi = int((x - radius) // COL), int((x + radius) // COL)
        for j in range(max(0, lo), min(self.cols, hi + 1)):
            if y >= self.ground_y - self.drift[j] - radius:
                self.drift[j] *= 0.82
        for f in self.flakes:
            if abs(f.x - x) < radius and abs(f.y - y) < radius:
                f.x += (f.x - x) * 0.25
                f.y += (f.y - y) * 0.1

    # ----- one tick -----------------------------------------------------
    def step(self, dt: float) -> None:
        dt = max(0.0, min(dt, 0.1))
        self.t += dt
        self._fill_flakes()
        w = self.wind()
        accumulate = self.settings.drifts > 0
        for f in self.flakes:
            f.phase += dt * 1.7
            f.x += (w * (0.4 + f.r * 0.2) + math.sin(f.phase) * f.sway) * dt
            f.y += f.fall * dt
            if f.x < -30:
                f.x += self.width + 60
            elif f.x > self.width + 30:
                f.x -= self.width + 60
            if f.y >= self.ground_y - self.height_at(f.x):
                if accumulate:
                    self._deposit(f.x, GAIN * f.r * f.r / 7.0)
                f.x, f.y = self.rng.uniform(-20, self.width + 20), -6.0
                f.r = self.rng.choice((1.1, 1.4, 1.8, 2.3, 2.9))
                f.fall = 28 + f.r * 17 + self.rng.uniform(-6, 6)
        if accumulate:
            self._relax(dt)
        else:
            self.drift = [0.0] * self.cols
