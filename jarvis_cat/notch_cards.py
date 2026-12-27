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

Two things the first pass got wrong, both fixed here:

  * Inner surfaces were flattened onto the *transparent* colour key, so every
    tile's rounded corners became holes and the white page showed through them.
    They are flattened onto the card colour instead (key=SURFACE).
  * The bottom corner radius (60 px) cut into the second tile row and text
    overflowed its cell. The radius is now small (22 px) and every line is
    clipped to its box, with only as many lines as the cell can hold.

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
HEADER_H = 44            # dot + wordmark row
COLS = 3
MIN_CELL_W = 92
MIN_CELL_H = 64
MAX_RADIUS = 18
PILL_MAX_H = 44          # at or below this the shape is a pill
CARD_RADIUS = 22         # the open card's bottom corners

TILE_LABELS = {
    "face": "Found",
    "note": "Note",
    "clip": "Clips",
    "media": "Now playing",
    "drop": "Drop a file",
    "camfx": "Camera FX",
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
    on a peek (a true pill end), a small fixed curve on an open card so the grid
    never runs into it.
    """
    h = max(0, int(height))
    s = max(0.5, float(scale))
    if h <= PILL_MAX_H:
        bottom = h / 2.0
    else:
        bottom = min(h * 0.16, CARD_RADIUS * s)
    return (0.0, 0.0, bottom, bottom)


def _round_rect(canvas, x, y, w, h, r, fill, outline="", width: int = 1, radii=None, key=KEY):
    """An antialiased rectangle on the canvas, with a polygon fallback.

    `key` is what the antialiased rim blends into. The outer card uses the
    transparent colour key; anything drawn *inside* the card must use the card
    colour, or its corners punch a hole straight through to the desktop.
    """
    w, h = int(w), int(h)
    if w <= 0 or h <= 0:
        return None
    rs = radii or (r, r, r, r)
    img = surface.bitmap(canvas, w, h, rs, fill, outline or None, width, key)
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


def clip_text(text: str, px: float, size: int = 9, scale: float = 1.0) -> str:
    """Fit one line inside px, adding an ellipsis when it will not.

    A width model, not a font measurement, so it works headless: a Segoe UI glyph
    of point size `size` is about 0.62 em wide, and an em is `size` px at 96 dpi
    times the display scale. Deliberately a little pessimistic — a line that
    ends early beats one that runs under the next tile.
    """
    text = str(text or "").replace("\r", " ").replace("\n", " ").strip()
    if not text:
        return ""
    per = max(1.0, float(size) * 0.62 * max(0.5, float(scale)))
    room = int(px // per)
    if room <= 0:
        return ""
    if len(text) <= room:
        return text
    if room == 1:
        return "…"
    return text[: room - 1].rstrip() + "…"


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


def _tile_lines(name: str, model, inner: int, s: float) -> list:
    """The text under a tile's label, as (text, colour, point size) rows."""
    small, tiny = 8, 7
    rows: list = []
    if name == "face":
        f = getattr(model, "face", None) or {}
        if not f:
            rows.append(("nothing in view", MUTED, small))
        else:
            score = f.get("score")
            rows.append((f"{round(score * 100)}% match" if score is not None else "watching",
                         ACCENT if score is not None else MUTED, small))
            if f.get("phrase"):
                rows.append((str(f["phrase"])[:90], TEXT, tiny))
            if f.get("place"):
                rows.append((str(f["place"])[:70], MUTED, tiny))
    elif name == "note":
        rows.append((model.note or "click, then type", TEXT if model.note else MUTED, small))
    elif name == "clip":
        items = list(model.clips[:2]) or ["(empty)"]
        for c in items:
            rows.append((str(c)[:80], TEXT if model.clips else MUTED, tiny))
    elif name == "media":
        rows.append((model.media.get("title") or "nothing playing", TEXT, small))
        if model.media.get("artist"):
            rows.append((str(model.media["artist"]), MUTED, tiny))
        rows.append(("prev  play  next", MUTED, tiny))
    elif name == "drop":
        rows.append(("drag here", MUTED, small))
    return [(clip_text(t, inner, size, s), colour, size) for t, colour, size in rows]


def _draw_rows(canvas, r: dict, rows: list, s: float) -> None:
    """Draw as many rows as the cell holds; never past its bottom edge."""
    pad = int(round(10 * s))
    x = r["x"] + pad
    y = r["y"] + int(round(42 * s))
    bottom = r["y"] + r["h"] - int(round(6 * s))
    for text, colour, size in rows:
        line_h = int(round((size + 5) * s))
        if y + line_h > bottom + int(round(2 * s)):
            break
        canvas.create_text(x, y, anchor="nw", text=text, fill=colour,
                           font=("Segoe UI", size))
        y += line_h


def render(canvas, model, width: int = 0, height: int = 0, tiles: list | None = None,
           scale: float = 1.0):
    """Draw the island for the current model state. Returns the tile rects."""
    tiles = list(tiles or ["face", "note", "clip", "media"])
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
        # key=SURFACE: the rim blends into the card, never into the see-through key.
        _round_rect(canvas, r["x"], r["y"], r["w"], r["h"], 12 * s,
                    CARD_ACTIVE if active else CARD, ACCENT if active else "", 1, None, SURFACE)
        _glyph(canvas, r["name"], r["x"] + 16 * s, r["y"] + 16 * s,
               ACCENT if active else MUTED, s)
        canvas.create_text(r["x"] + 10 * s, r["y"] + 28 * s, anchor="nw",
                           text=TILE_LABELS.get(r["name"], r["name"]).upper(),
                           fill=TEXT, font=("Segoe UI", 7, "bold"))
        inner = max(20, r["w"] - int(round(20 * s)))
        _draw_rows(canvas, r, _tile_lines(r["name"], model, inner, s), s)
    return rects
