"""
jarvis_cat/notch_cards.py — what the island actually shows, and how it is laid out.

Design rules, from how the real thing is built:

  * the island hangs off the top edge: the top corners are square, only the
    bottom corners are round, so it grows out of the screen instead of floating
    under it with a gap
  * the surface is the same near-black as the notch, so the panel reads as part
    of the hardware rather than a card stuck to it
  * everything inside is concentric: one equal margin all round
  * the hairline only exists when the card is open — a closed pill needs none
  * the tiles are a grid, not a squeezed row: a crowded row is slower to read
  * type carries the hierarchy (wordmark, label, meta), never colour alone

Every rounded surface is an antialiased bitmap from jarvis_cat.surface, because
Tk's canvas cannot antialias a corner. Text stays a Tk text item so ClearType
keeps it sharp.

Geometry carries no Tk, so it all tests headless.
"""

from __future__ import annotations

import math

from . import surface

SURFACE = "#0b0b0d"
CARD = "#16161a"
CARD_ACTIVE = "#1e1e26"
HAIRLINE = "#26262d"
TEXT = "#f2f2f5"
MUTED = "#8b8b95"
ACCENT = "#5b8cff"
KEY = surface.KEY

PAD = 14                 # the one concentric margin, all four sides
GAP = 10                 # between cells
HEADER_H = 46            # dot + wordmark row
COLS = 3
MIN_CELL_W = 92
MIN_CELL_H = 52
MAX_RADIUS = 18
PILL_MAX_H = 44          # at or below this the shape is a pill

TILE_LABELS = {
    "face": "Found",
    "note": "Note",
    "clip": "Clips",
    "media": "Now playing",
    "drop": "Drop a file",
}


def radius_for(height: int) -> float:
    """Corner radius from the height: a humble pill when small, a card when open."""
    h = max(0, int(height))
    if h <= 0:
        return MAX_RADIUS
    return max(2.0, min(float(MAX_RADIUS), h / 2.0))


def is_pill(height: int) -> bool:
    return 0 < height <= PILL_MAX_H


def shape_radii(height: int, scale: float = 1.0) -> tuple[float, float, float, float]:
    """Per-corner radii, top-left first.

    The top corners are square so the island is flush with the screen edge — the
    shape the real notch has. The bottom corners carry the round: half the height
    on a peek, a much gentler curve on an open card (half of 210 px would read as
    a leaf, not a panel).
    """
    h = max(0, int(height))
    s = max(0.5, float(scale))
    if h <= PILL_MAX_H:
        bottom = h / 2.0
    else:
        bottom = min(h * 0.28, 60 * s)
    return (0.0, 0.0, bottom, bottom)


def _round_rect(canvas, x, y, w, h, r, fill, outline="", width: int = 1, radii=None):
    """An antialiased rectangle on the canvas, with a polygon fallback."""
    w, h = int(w), int(h)
    if w <= 0 or h <= 0:
        return None
    rs = radii or (r, r, r, r)
    img = surface.bitmap(canvas, w, h, rs, fill, outline or None, width, KEY)
    if img is not None:
        return canvas.create_image(x, y, anchor="nw", image=img)

    r = max(0, min(r, w / 2, h / 2))
    pts = []
    for cx, cy, start in ((x + w - r, y + r, -90), (x + w - r, y + h - r, 0),
                          (x + r, y + h - r, 90), (x + r, y + r, 180)):
        for i in range(5):
            a = math.radians(start + 18 * i)
            pts += [cx + r * math.cos(a), cy + r * math.sin(a)]
    return canvas.create_polygon(pts, smooth=True, fill=fill, outline=outline or fill)


def card_rect(width: int, height: int, scale: float = 1.0) -> dict:
    """The inner area the tiles live in: concentric, under the header."""
    s = max(0.5, float(scale))
    pad = PAD * s
    header = HEADER_H * s
    return {"x": pad, "y": header, "w": max(0, width - pad * 2), "h": max(0, height - header - pad)}


def tile_rects(width: int, height: int, tiles: list, scale: float = 1.0) -> list:
    """Lay tiles in an equal 3-column grid. Empty for a pill or a zero-size island."""
    if width <= 0 or height <= 0 or not tiles or is_pill(height / max(0.5, scale)):
        return []
    s = max(0.5, float(scale))
    gap = GAP * s
    min_w = MIN_CELL_W * s
    min_h = MIN_CELL_H * s
    area = card_rect(width, height, s)
    if area["w"] <= 0 or area["h"] <= 0:
        return []
    cols = max(1, min(COLS, int(area["w"] // min_w) or 1))
    cell_w = (area["w"] - gap * (cols - 1)) / cols
    if cell_w < min_w:
        return []
    rows = min(max(1, -(-len(tiles) // cols)), max(1, int((area["h"] + gap) // (min_h + gap))))
    cell_h = (area["h"] - gap * (rows - 1)) / rows
    if cell_h < min_h:
        return []
    rects = []
    for i, name in enumerate(tiles[: rows * cols]):
        r, c = divmod(i, cols)
        rects.append({
            "name": name,
            "x": int(round(area["x"] + c * (cell_w + gap))),
            "y": int(round(area["y"] + r * (cell_h + gap))),
            "w": int(round(cell_w)),
            "h": int(round(cell_h)),
        })
    return rects


def hit_test(x: int, y: int, rects: list) -> str | None:
    for r in rects:
        if r["x"] <= x <= r["x"] + r["w"] and r["y"] <= y <= r["y"] + r["h"]:
            return r["name"]
    return None


# ── glyphs, drawn as shapes so no font glyph can go missing ───────────────────

def _glyph(canvas, name: str, cx: int, cy: int, colour: str, s: float = 1.0) -> None:
    u = 1.0 * s
    kw = {"fill": colour, "outline": ""}
    if name == "face":
        canvas.create_oval(cx - 7 * u, cy - 7 * u, cx + 7 * u, cy + 7 * u, outline=colour, width=1.5, fill="")
        canvas.create_oval(cx - 2.5 * u, cy - 2.5 * u, cx + 2.5 * u, cy + 2.5 * u, **kw)
    elif name == "note":
        for i in range(3):
            canvas.create_line(cx - 8 * u, cy - 5 * u + i * 5 * u,
                               cx + 8 * u - (i == 2) * 5 * u, cy - 5 * u + i * 5 * u, fill=colour)
    elif name == "clip":
        canvas.create_rectangle(cx - 7 * u, cy - 6 * u, cx + 3 * u, cy + 6 * u, outline=colour, fill="")
        canvas.create_rectangle(cx - 3 * u, cy - 9 * u, cx + 7 * u, cy + 3 * u, outline=colour, fill="")
    elif name == "media":
        canvas.create_polygon([cx - 4 * u, cy - 7 * u, cx + 7 * u, cy, cx - 4 * u, cy + 7 * u], **kw)
    elif name == "drop":
        canvas.create_line(cx, cy - 8 * u, cx, cy + 4 * u, fill=colour)
        canvas.create_line(cx - 5 * u, cy - 1 * u, cx, cy + 4 * u, fill=colour)
        canvas.create_line(cx + 5 * u, cy - 1 * u, cx, cy + 4 * u, fill=colour)


def _peek(canvas, w: int, h: int, s: float) -> None:
    """The closed pill: a dot and the wordmark, nothing else. It is 34 px tall."""
    cy = h // 2
    pad = PAD * s
    canvas.create_oval(pad, cy - 4 * s, pad + 8 * s, cy + 4 * s, fill=ACCENT, outline="")
    canvas.create_text(pad + 16 * s, cy, anchor="w", text="JARVIS", fill=TEXT,
                       font=("Segoe UI", 10, "bold"))


def _tile_body(canvas, r: dict, name: str, model, s: float) -> None:
    """The meta line under a tile's label."""
    pad = 10 * s
    body_y = r["y"] + 44 * s
    inner = r["w"] - 2 * pad
    small = ("Segoe UI", 9)
    tiny = ("Segoe UI", 8)
    if name == "face":
        f = getattr(model, "face", None) or {}
        if not f:
            canvas.create_text(r["x"] + pad, body_y, anchor="nw", width=max(20, inner),
                               text="nothing in view", fill=MUTED, font=small)
            return
        score = f.get("score")
        canvas.create_text(r["x"] + pad, body_y, anchor="nw",
                           text=f"{round(score * 100)}% match" if score is not None else "watching",
                           fill=ACCENT if score is not None else MUTED,
                           font=("Segoe UI", 9, "bold"))
        if f.get("phrase"):
            canvas.create_text(r["x"] + pad, body_y + 15 * s, anchor="nw", width=max(20, inner),
                               text=str(f["phrase"])[:90], fill=TEXT, font=tiny)
        if f.get("place"):
            canvas.create_text(r["x"] + pad, body_y + 40 * s, anchor="nw", width=max(20, inner),
                               text=str(f["place"])[:70], fill=MUTED, font=tiny)
        if f.get("gevUrl"):
            canvas.create_text(r["x"] + pad, r["y"] + r["h"] - 16 * s, anchor="nw",
                               text="open map", fill=ACCENT, font=tiny)
    elif name == "note":
        canvas.create_text(r["x"] + pad, body_y, anchor="nw", width=max(20, inner),
                           text=(model.note or "click, then type")[:160],
                           fill=TEXT if model.note else MUTED, font=small)
    elif name == "clip":
        items = model.clips[:3] or ["(empty)"]
        for i, c in enumerate(items):
            canvas.create_text(r["x"] + pad, body_y + i * 14 * s, anchor="nw", width=max(20, inner),
                               text=str(c)[:28], fill=TEXT if model.clips else MUTED, font=tiny)
    elif name == "media":
        canvas.create_text(r["x"] + pad, body_y, anchor="nw", width=max(20, inner),
                           text=(model.media.get("title") or "nothing playing")[:40],
                           fill=TEXT, font=small)
        artist = model.media.get("artist") or ""
        if artist:
            canvas.create_text(r["x"] + pad, body_y + 14 * s, anchor="nw", width=max(20, inner),
                               text=artist[:40], fill=MUTED, font=tiny)
        for i, word in enumerate(("prev", "play", "next")):
            canvas.create_text(r["x"] + 16 * s + i * 24 * s, r["y"] + r["h"] - 14 * s,
                               text=word, fill=TEXT, font=tiny)
    elif name == "drop":
        canvas.create_text(r["x"] + r["w"] / 2, body_y + 8 * s, anchor="n",
                           text="drag here", fill=MUTED, font=small)


def render(canvas, model, width: int = 0, height: int = 0, tiles: list | None = None,
           scale: float = 1.0):
    """Draw the island for the current model state. Returns the tile rects."""
    tiles = list(tiles or ["note", "clip", "media", "drop"])
    s = max(0.5, float(scale))
    w = width or int(canvas.winfo_width() or 0)
    h = height or int(canvas.winfo_height() or 0)
    if w <= 1 or h <= 1:
        return []

    pill = is_pill(h / s) or model.state == "peek"

    if pill:
        radii = shape_radii(h, s)
        _round_rect(canvas, 0, 0, w, h, radii[3], SURFACE, radii=radii)
        _peek(canvas, w, h, s)
        return []

    radii = shape_radii(h, s)
    _round_rect(canvas, 0, 0, w, h, radii[3], SURFACE, HAIRLINE, 1, radii)

    pad = PAD * s
    anchor_y = pad + 6 * s
    canvas.create_oval(pad, anchor_y - 4 * s, pad + 8 * s, anchor_y + 4 * s, fill=ACCENT, outline="")
    canvas.create_text(pad + 16 * s, anchor_y, anchor="w", text="JARVIS", fill=TEXT,
                       font=("Segoe UI", 10, "bold"))
    if model.state == "open":
        canvas.create_text(w - pad, anchor_y, anchor="e", text="esc", fill=MUTED,
                           font=("Segoe UI", 8))

    rects = tile_rects(w, h, tiles, s)
    for r in rects:
        active = model.tile == r["name"]
        _round_rect(canvas, r["x"], r["y"], r["w"], r["h"], 12 * s,
                    CARD_ACTIVE if active else CARD, ACCENT if active else "")
        _glyph(canvas, r["name"], r["x"] + 16 * s, r["y"] + 16 * s,
               ACCENT if active else MUTED, s)
        canvas.create_text(r["x"] + 10 * s, r["y"] + 30 * s, anchor="nw",
                           text=TILE_LABELS.get(r["name"], r["name"]).upper(),
                           fill=TEXT, font=("Segoe UI", 7, "bold"))
        _tile_body(canvas, r, r["name"], model, s)
    return rects
