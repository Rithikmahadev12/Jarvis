"""Pixel-art cat frames, generated from shapes with an automatic outline.

No Qt in here: frame() returns (width, height, RGBA bytes) so it can be
previewed or tested anywhere.
"""

from __future__ import annotations

from functools import lru_cache

N = 40
EMPTY = None
OUTLINE = (9, 12, 20, 255)
BODY = (28, 34, 48, 255)
LIGHT = (47, 58, 80, 255)
RIM = (86, 104, 140, 255)
PINK = (222, 128, 156, 255)
CYAN = (0, 229, 255, 255)
CYAN_D = (0, 150, 190, 255)
WHITE = (255, 255, 255, 255)
MOUTH = (110, 30, 54, 255)
WHISK = (170, 184, 210, 255)


def _grid():
    return [[EMPTY] * N for _ in range(N)]


def _ellipse(g, cx, cy, rx, ry, col):
    for y in range(N):
        for x in range(N):
            if ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 <= 1.0:
                g[y][x] = col


def _tri(g, pts, col):
    (x1, y1), (x2, y2), (x3, y3) = pts

    def side(px, py, ax, ay, bx, by):
        return (px - bx) * (ay - by) - (ax - bx) * (py - by)

    for y in range(N):
        for x in range(N):
            d1, d2, d3 = side(x, y, x1, y1, x2, y2), side(x, y, x2, y2, x3, y3), side(x, y, x3, y3, x1, y1)
            neg = d1 < 0 or d2 < 0 or d3 < 0
            pos = d1 > 0 or d2 > 0 or d3 > 0
            if not (neg and pos):
                g[y][x] = col


def _px(g, x, y, col):
    if 0 <= x < N and 0 <= y < N:
        g[y][x] = col


TAILS = [
    [(30, 35), (32, 34), (33, 32), (34, 30), (34, 28), (33, 26)],
    [(30, 35), (32, 35), (34, 34), (35, 32), (35, 30), (35, 28)],
    [(30, 35), (32, 34), (33, 33), (34, 31), (34, 29), (35, 27)],
    [(30, 35), (31, 33), (31, 31), (30, 29), (29, 27), (28, 26)],
]


def _build(eyes: str, mouth: str, tail: int, paw: int) -> list:
    g = _grid()
    for x, y in TAILS[tail]:
        for dx in (0, 1):
            _px(g, x + dx, y, BODY)
            _px(g, x + dx, y + 1, BODY)
    _ellipse(g, 20, 29, 11, 8.5, BODY)               # body
    _tri(g, [(9, 14), (10, 5), (19, 10)], BODY)        # ears
    _tri(g, [(30, 14), (29, 5), (20, 10)], BODY)
    _ellipse(g, 20, 18, 12, 9, BODY)                  # head
    _tri(g, [(11, 11), (11, 8), (14, 10)], PINK)       # inner ears
    _tri(g, [(28, 11), (28, 8), (25, 10)], PINK)

    # top-edge highlight and belly light
    filled = [[c is not EMPTY for c in row] for row in g]
    for y in range(1, N):
        for x in range(N):
            if filled[y][x] and not filled[y - 1][x] and g[y][x] == BODY:
                g[y][x] = LIGHT
    for y in range(28, 37):
        for x in range(15, 26):
            if g[y][x] == BODY and ((x - 20) / 5.0) ** 2 + ((y - 33) / 4.0) ** 2 <= 1.0:
                g[y][x] = LIGHT

    # paws
    for cx in (15, 24):
        up = 1 if (paw == 1 and cx == 15) or (paw == 2 and cx == 24) else 0
        _ellipse(g, cx, 36 - up, 3.2, 2.0, LIGHT)

    # collar and reactor
    for x in range(13, 27):
        yy = 24 + (1 if 15 <= x <= 24 else 0)
        _px(g, x, yy, CYAN_D)
    for x, y in ((19, 26), (20, 26), (19, 27), (20, 27)):
        _px(g, x, y, WHITE if (x, y) == (19, 26) else CYAN)

    # eyes (left x=14..16, right x=23..25)
    for ex in (14, 23):
        if eyes == "open":
            for dy in range(4):
                for dx in range(3):
                    _px(g, ex + dx, 15 + dy, CYAN if dy < 3 else CYAN_D)
            _px(g, ex, 15, WHITE)
            _px(g, ex + 1, 17, OUTLINE)
        elif eyes == "narrow":
            for dx in range(3):
                _px(g, ex + dx, 16, CYAN)
                _px(g, ex + dx, 17, CYAN_D)
        elif eyes == "blink":
            for dx in range(3):
                _px(g, ex + dx, 17, CYAN)
        elif eyes == "sleep":
            _px(g, ex, 16, CYAN_D)
            _px(g, ex + 1, 17, CYAN_D)
            _px(g, ex + 2, 16, CYAN_D)

    # nose, mouth, whiskers
    _px(g, 19, 20, PINK)
    _px(g, 20, 20, PINK)
    if mouth == "open":
        for x in (19, 20):
            _px(g, x, 21, MOUTH)
            _px(g, x, 22, MOUTH)
    else:
        _px(g, 18, 22, OUTLINE)
        _px(g, 19, 21, OUTLINE)
        _px(g, 20, 21, OUTLINE)
        _px(g, 21, 22, OUTLINE)
    for dx, y in ((-1, 20), (-2, 21), (-3, 22)):
        _px(g, 12 + dx, y, WHISK)
        _px(g, 12 + dx - 1, y, WHISK)
        _px(g, 27 - dx, y, WHISK)
        _px(g, 27 - dx + 1, y, WHISK)

    # rim light on the left edge of head and body
    for y in range(N):
        for x in range(1, N - 1):
            if g[y][x] in (BODY,) and g[y][x - 1] is EMPTY and y > 24:
                g[y][x] = RIM

    # outline: every empty pixel touching a filled one
    out = [row[:] for row in g]
    for y in range(N):
        for x in range(N):
            if g[y][x] is EMPTY:
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < N and 0 <= ny < N and g[ny][nx] is not EMPTY:
                        out[y][x] = OUTLINE
                        break
    return out


@lru_cache(maxsize=None)
def frame(eyes: str = "open", mouth: str = "closed", tail: int = 0, paw: int = 0):
    grid = _build(eyes, mouth, tail, paw)
    raw = bytearray()
    for row in grid:
        for c in row:
            raw += bytes(c) if c is not EMPTY else b"\x00\x00\x00\x00"
    return N, N, bytes(raw)
