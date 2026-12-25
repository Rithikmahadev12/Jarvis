"""
jarvis_cat/notch_cards.py — what the island actually shows, and how it is laid out.

Design rules, from how the good ones are built:

  * the surface is the same near-black as the notch, so the panel grows out of
    the hardware instead of sitting on it
  * everything inside is concentric with the shape: one equal margin all round,
    and the corner radius follows the height (a peek is a pill, an open card is
    a card)
  * the hairline only exists when the card is open — a closed pill needs none
  * the tiles are a grid, not a squeezed row: a crowded row is slower to read
  * type carries the hierarchy (wordmark, label, meta), never colour alone

Draw only: every tile gets a rect and the click handler maps a point back to a
tile name. The geometry carries no Tk so it all tests headless.
"""

from __future__ import annotations

SURFACE = "#0b0b0d"
CARD = "#16161a"
CARD_ACTIVE = "#1e1e26"
HAIRLINE = "#26262d"
TEXT = "#f2f2f5"
MUTED = "#8b8b95"
ACCENT = "#5b8cff"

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


def _round_rect(canvas, x, y, w, h, r, **kw):
    """Rounded rect as a smoothed polygon. Tk has no native one."""
    r = max(0, min(r, w / 2, h / 2))
    pts = []
    for cx, cy, start in ((x + w - r, y + r, -90), (x + w - r, y + h - r, 0),
                          (x + r, y + h - r, 90), (x + r, y + r, 180)):
        for i in range(5):
            import math
            a = math.radians(start + 18 * i)
            pts += [cx + r * math.cos(a), cy + r * math.sin(a)]
    return canvas.create_polygon(pts, smooth=True, **kw)


def card_rect(width: int, height: int) -> dict:
    """The inner area the tiles live in: concentric, under the header."""
    return {"x": PAD, "y": HEADER_H,
            "w": max(0, width - PAD * 2), "h": max(0, height - HEADER_H - PAD)}


def tile_rects(width: int, height: int, tiles: list[str]) -> list[dict]:
    """Lay tiles in an equal 3-column grid. Empty for a pill or a zero-size island."""
    if width <= 0 or height <= 0 or not tiles or is_pill(height):
        return []
    area = card_rect(width, height)
    if area["w"] <= 0 or area["h"] <= 0:
        return []
    cols = max(1, min(COLS, area["w"] // MIN_CELL_W or 1))
    cell_w = (area["w"] - GAP * (cols - 1)) // cols
    if cell_w < MIN_CELL_W:
        return []
    rows = min(max(1, -(-len(tiles) // cols)), max(1, (area["h"] + GAP) // (MIN_CELL_H + GAP)))
    cell_h = (area["h"] - GAP * (rows - 1)) // rows
    if cell_h < MIN_CELL_H:
        return []
    rects = []
    for i, name in enumerate(tiles[: rows * cols]):
        r, c = divmod(i, cols)
        rects.append({
            "name": name,
            "x": area["x"] + c * (cell_w + GAP),
            "y": area["y"] + r * (cell_h + GAP),
            "w": cell_w,
            "h": cell_h,
        })
    return rects


def hit_test(x: int, y: int, rects: list[dict]) -> str | None:
    for r in rects:
        if r["x"] <= x <= r["x"] + r["w"] and r["y"] <= y <= r["y"] + r["h"]:
            return r["name"]
    return None


# ── glyphs, drawn as shapes so no font glyph can go missing ───────────────────

def _glyph(canvas, name: str, cx: int, cy: int, colour: str) -> None:
    kw = {"fill": colour, "outline": ""}
    if name == "face":
        canvas.create_oval(cx - 7, cy - 7, cx + 7, cy + 7, outline=colour, width=1.5, fill="")
        canvas.create_oval(cx - 2.5, cy - 2.5, cx + 2.5, cy + 2.5, **kw)
    elif name == "note":
        for i in range(3):
            canvas.create_line(cx - 8, cy - 5 + i * 5, cx + 8 - (i == 2) * 5, cy - 5 + i * 5, fill=colour)
    elif name == "clip":
        canvas.create_rectangle(cx - 7, cy - 6, cx + 3, cy + 6, outline=colour, fill="")
        canvas.create_rectangle(cx - 3, cy - 9, cx + 7, cy + 3, outline=colour, fill="")
    elif name == "media":
        canvas.create_polygon([cx - 4, cy - 7, cx + 7, cy, cx - 4, cy + 7], **kw)
    elif name == "drop":
        canvas.create_line(cx, cy - 8, cx, cy + 4, fill=colour)
        canvas.create_line(cx - 5, cy - 1, cx, cy + 4, fill=colour)
        canvas.create_line(cx + 5, cy - 1, cx, cy + 4, fill=colour)


def _peek(canvas, w: int, h: int) -> None:
    """The closed pill: dot, wordmark, and how to get in. No hairline."""
    cy = h // 2
    canvas.create_oval(PAD + 2, cy - 4, PAD + 10, cy + 4, fill=ACCENT, outline="")
    canvas.create_text(PAD + 18, cy, anchor="w", text="JARVIS", fill=TEXT,
                       font=("Segoe UI", 10, "bold"))
    canvas.create_text(max(PAD + 60, w - PAD), cy, anchor="e", text="tap to open",
                       fill=MUTED, font=("Segoe UI", 9))


def _tile_body(canvas, r: dict, name: str, model) -> None:
    """The meta line under a tile's label."""
    body_y = r["y"] + 44
    inner = r["w"] - 20
    if name == "face":
        f = getattr(model, "face", None) or {}
        if not f:
            canvas.create_text(r["x"] + 10, body_y, anchor="nw", width=max(20, inner),
                               text="nothing in view", fill=MUTED, font=("Segoe UI", 9))
            return
        score = f.get("score")
        canvas.create_text(r["x"] + 10, body_y, anchor="nw",
                           text=f"{round(score * 100)}% match" if score is not None else "watching",
                           fill=ACCENT if score is not None else MUTED,
                           font=("Segoe UI", 9, "bold"))
        if f.get("phrase"):
            canvas.create_text(r["x"] + 10, body_y + 15, anchor="nw", width=max(20, inner),
                               text=str(f["phrase"])[:90], fill=TEXT, font=("Segoe UI", 8))
        if f.get("place"):
            canvas.create_text(r["x"] + 10, body_y + 40, anchor="nw", width=max(20, inner),
                               text=str(f["place"])[:70], fill=MUTED, font=("Segoe UI", 8))
        if f.get("gevUrl"):
            canvas.create_text(r["x"] + 10, r["y"] + r["h"] - 16, anchor="nw",
                               text="open map", fill=ACCENT, font=("Segoe UI", 8))
    elif name == "note":
        canvas.create_text(r["x"] + 10, body_y, anchor="nw", width=max(20, inner),
                           text=(model.note or "click, then type")[:160],
                           fill=TEXT if model.note else MUTED, font=("Segoe UI", 9))
    elif name == "clip":
        items = model.clips[:3] or ["(empty)"]
        for i, c in enumerate(items):
            canvas.create_text(r["x"] + 10, body_y + i * 14, anchor="nw", width=max(20, inner),
                               text=str(c)[:28], fill=TEXT if model.clips else MUTED,
                               font=("Segoe UI", 8))
    elif name == "media":
        canvas.create_text(r["x"] + 10, body_y, anchor="nw", width=max(20, inner),
                           text=(model.media.get("title") or "nothing playing")[:40],
                           fill=TEXT, font=("Segoe UI", 9))
        artist = model.media.get("artist") or ""
        if artist:
            canvas.create_text(r["x"] + 10, body_y + 14, anchor="nw", width=max(20, inner),
                               text=artist[:40], fill=MUTED, font=("Segoe UI", 8))
        for i, word in enumerate(("prev", "play", "next")):
            canvas.create_text(r["x"] + 16 + i * 24, r["y"] + r["h"] - 14,
                               text=word, fill=TEXT, font=("Segoe UI", 8))
    elif name == "drop":
        canvas.create_text(r["x"] + r["w"] / 2, body_y + 8, anchor="n",
                           text="drag here", fill=MUTED, font=("Segoe UI", 9))


def render(canvas, model, width: int = 0, height: int = 0, tiles: list[str] | None = None):
    """Draw the island for the current model state. Returns the tile rects."""
    tiles = list(tiles or ["note", "clip", "media", "drop"])
    w = width or int(canvas.winfo_width() or 0)
    h = height or int(canvas.winfo_height() or 0)
    if w <= 1 or h <= 1:
        return []

    radius = radius_for(h)
    pill = is_pill(h) or model.state == "peek"

    if pill:
        _round_rect(canvas, 0, 0, w, h, radius, fill=SURFACE, outline="")
        _peek(canvas, w, h)
        return []

    _round_rect(canvas, 0, 0, w - 1, h - 1, radius, fill=SURFACE, outline=HAIRLINE)
    anchor_y = PAD + 6
    canvas.create_oval(PAD + 2, anchor_y - 4, PAD + 10, anchor_y + 4, fill=ACCENT, outline="")
    canvas.create_text(PAD + 18, anchor_y, anchor="w", text="JARVIS", fill=TEXT,
                       font=("Segoe UI", 10, "bold"))
    if model.state == "open":
        canvas.create_text(w - PAD, anchor_y, anchor="e", text="esc", fill=MUTED,
                           font=("Segoe UI", 8))

    rects = tile_rects(w, h, tiles)
    for r in rects:
        active = model.tile == r["name"]
        _round_rect(canvas, r["x"], r["y"], r["w"], r["h"], 12,
                    fill=CARD_ACTIVE if active else CARD,
                    outline=ACCENT if active else "")
        _glyph(canvas, r["name"], r["x"] + 16, r["y"] + 16, ACCENT if active else MUTED)
        canvas.create_text(r["x"] + 10, r["y"] + 30, anchor="nw",
                           text=TILE_LABELS.get(r["name"], r["name"]).upper(),
                           fill=TEXT, font=("Segoe UI", 7, "bold"))
        _tile_body(canvas, r, r["name"], model)
    return rects
