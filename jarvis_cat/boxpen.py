"""A rectangle drawn in the air with the fingertip becomes a region.

Pure maths on normalized points, so it runs with no OpenCV, no MediaPipe and no
camera: the tests feed it a synthetic hand path. The path has to travel, come back
near where it started and actually trace the corners - a circle, a swipe or a shaky
hand does not qualify, which is what keeps Teams calls from opening portals at random.
"""

from __future__ import annotations

import math
from typing import Optional

START_EPS = 0.02        # how far the fingertip must travel before a box counts as started
MIN_SIDE = 0.10         # both sides, as a fraction of the frame
MIN_TRAVEL = 0.36       # total path length, so a jiggle cannot close on itself
CLOSE_EPS = 0.055       # the end has to come back this near the start
CORNER_EPS = 0.075      # a corner counts if the path passes this near it
MIN_CORNERS = 3
SHARP_TURN = 55.0       # degrees; a corner, not a curve
MAX_SECONDS = 5.0
MAX_RATIO = 1.8         # path length over perimeter; a circle is ~1.27, a box ~1.0
COOLDOWN = 0.9
GAP_RESET = 1.1         # hand lost longer than this: throw the stroke away


def _dist(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _bbox(points):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys))


def _heading(a, b) -> float:
    return math.atan2(b[1] - a[1], b[0] - a[0])


def _turn(p0, p1, p2) -> float:
    """Degrees the path turns at p1. A box corner is ~90; a circle is ~4."""
    delta = abs(_heading(p1, p2) - _heading(p0, p1))
    return math.degrees(delta if delta <= math.pi else 2 * math.pi - delta)


def _corners_ok(points, box) -> bool:
    """Sharp turns that land on the corners of the box. What separates a square from a circle."""
    x0, y0, x1, y1 = box
    corners = ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    hits = 0
    for i in range(1, len(points) - 1):
        if _turn(points[i - 1], points[i], points[i + 1]) < SHARP_TURN:
            continue
        if min(_dist(points[i], c) for c in corners) <= CORNER_EPS:
            hits += 1
    return hits >= MIN_CORNERS


class BoxPen:
    """Feed fingertip points; get a normalized (x0, y0, x1, y1) back when one is drawn."""

    def __init__(self) -> None:
        self.points: list = []
        self.travel = 0.0
        self.started_at = 0.0
        self.last_seen = 0.0
        self.cool_until = 0.0
        self.drawing = False

    def reset(self) -> None:
        self.points = []
        self.travel = 0.0
        self.drawing = False

    def feed(self, point: Optional[tuple], now: float) -> Optional[tuple]:
        """One fingertip sample per frame. None while nothing has been closed."""
        if now < self.cool_until:
            self.reset()
            return None
        if point is None:
            if self.drawing and now - self.last_seen > GAP_RESET:
                self.reset()
            return None
        x, y = float(point[0]), float(point[1])
        if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
            return None
        if not self.drawing:
            self.drawing = True
            self.started_at = now
            self.points = [(x, y)]
            self.travel = 0.0
            self.last_seen = now
            return None
        prev = self.points[-1]
        self.travel += _dist(prev, (x, y))
        self.points.append((x, y))
        self.last_seen = now
        if now - self.started_at > MAX_SECONDS:
            self.reset()
            return None
        if self.travel < MIN_TRAVEL:
            return None
        box = _bbox(self.points)
        w, h = box[2] - box[0], box[3] - box[1]
        if w < MIN_SIDE or h < MIN_SIDE:
            return None
        perimeter = 2 * (w + h)
        if self.travel > perimeter * MAX_RATIO:
            self.reset()
            return None
        if _dist((x, y), self.points[0]) > CLOSE_EPS:
            return None
        if not _corners_ok(self.points, box):
            return None
        self.reset()
        self.cool_until = now + COOLDOWN
        return box
