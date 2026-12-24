"""
jarvis_cat/notch_cards.py — what the island actually shows.

veylit's tiles, kept: a quick note, the clipboard shelf, now-playing with
transport, and a drop target. Tile list and order come from config so they can
be rearranged or turned off without touching this file.

Draw only: every tile gets a rect and a label, and click handling maps a point
back to a tile. That keeps the geometry testable and the Tk surface thin.
"""

from __future__ import annotations

BG = "#101014"
FG = "#f2f2f5"
MUTED = "#8b8b95"
ACCENT = "#5b8cff"
PAD = 12
RADIUS = 14

TILE_LABELS = {
    "face": "Found",
    "note": "Note",
    "clip": "Clips",
    "media": "Now playing",
    "drop": "Drop a file",
}


def _round_rect(canvas, x, y, w, h, r, **kw):
    points = [x + r, y, x + w - r, y, x + w, y, x + w, y + r, x + w, y + h - r,
              x + w, y + h, x + w - r, y + h, x + r, y + h, x, y + h, x, y + h - r,
              x, y + r, x, y, x + r, y]
    return canvas.create_polygon(points, smooth=True, **kw)


def tile_rects(width: int, height: int, tiles: list[str]) -> list[dict]:
    """Lay tiles in a row under the header. Empty list for a zero-size island."""
    if width <= 0 or height <= 0 or not tiles:
        return []
    top = 32
    usable_h = max(20, height - top - PAD)
    n = max(1, len(tiles))
    cell = max(40, (width - PAD * (n + 1)) // n)
    rects = []
    for i, name in enumerate(tiles):
        x = PAD + i * (cell + PAD)
        rects.append({"name": name, "x": x, "y": top, "w": cell, "h": usable_h})
    return rects


def hit_test(x: int, y: int, rects: list[dict]) -> str | None:
    for r in rects:
        if r["x"] <= x <= r["x"] + r["w"] and r["y"] <= y <= r["y"] + r["h"]:
            return r["name"]
    return None


def render(canvas, model, width: int = 0, height: int = 0, tiles: list[str] | None = None):
    """Draw the island for the current model state. Returns the tile rects."""
    tiles = tiles or ["note", "clip", "media", "drop"]
    w = width or int(canvas.winfo_width() or 0)
    h = height or int(canvas.winfo_height() or 0)
    if w <= 1 or h <= 1:
        return []

    _round_rect(canvas, 0, 0, w, h, RADIUS, fill=BG, outline="")
    canvas.create_oval(PAD, 12, PAD + 8, 20, fill=ACCENT, outline="")
    canvas.create_text(PAD + 16, 16, anchor="w", text="JARVIS", fill=FG, font=("Segoe UI", 10, "bold"))

    if model.state == "peek":
        canvas.create_text(w - PAD, 16, anchor="e", text="tap to open", fill=MUTED, font=("Segoe UI", 9))
        return []

    rects = tile_rects(w, h, tiles)
    for r in rects:
        active = model.tile == r["name"]
        _round_rect(canvas, r["x"], r["y"], r["w"], r["h"], 10,
                    fill="#1b1b22" if not active else "#23233a", outline=ACCENT if active else "")
        canvas.create_text(r["x"] + r["w"] / 2, r["y"] + 16, text=TILE_LABELS.get(r["name"], r["name"]), fill=FG, font=("Segoe UI", 9, "bold"))

        if r["name"] == "face":
            f = getattr(model, "face", None) or {}
            if not f:
                canvas.create_text(r["x"] + 8, r["y"] + 34, anchor="nw", width=r["w"] - 12,
                                   text="nothing in view", fill=MUTED, font=("Segoe UI", 9))
            else:
                score = f.get("score")
                head = f"{round(score * 100)}% match" if score is not None else "watching"
                canvas.create_text(r["x"] + 8, r["y"] + 34, anchor="nw", text=head,
                                   fill=ACCENT if score is not None else MUTED, font=("Segoe UI", 9, "bold"))
                if f.get("phrase"):
                    canvas.create_text(r["x"] + 8, r["y"] + 48, anchor="nw", width=r["w"] - 12,
                                       text=str(f["phrase"])[:90], fill=FG, font=("Segoe UI", 8))
                if f.get("place"):
                    canvas.create_text(r["x"] + 8, r["y"] + 74, anchor="nw", width=r["w"] - 12,
                                       text=str(f["place"])[:70], fill=MUTED, font=("Segoe UI", 8))
                if f.get("gevUrl"):
                    canvas.create_text(r["x"] + 8, r["y"] + r["h"] - 14, anchor="nw", text="open map",
                                       fill=ACCENT, font=("Segoe UI", 8))
        elif r["name"] == "note":
            canvas.create_text(r["x"] + 8, r["y"] + 34, anchor="nw", width=r["w"] - 16,
                               text=(model.note or "click, then type")[:160], fill=FG if model.note else MUTED, font=("Segoe UI", 9))
        elif r["name"] == "clip":
            items = model.clips[:3] or ["(empty)"]
            for i, c in enumerate(items):
                canvas.create_text(r["x"] + 8, r["y"] + 34 + i * 14, anchor="nw", width=r["w"] - 16,
                                   text=str(c)[:28], fill=FG if model.clips else MUTED, font=("Segoe UI", 8))
        elif r["name"] == "media":
            title = model.media.get("title") or "nothing playing"
            artist = model.media.get("artist") or ""
            canvas.create_text(r["x"] + 8, r["y"] + 34, anchor="nw", width=r["w"] - 16, text=title[:40], fill=FG, font=("Segoe UI", 9))
            if artist:
                canvas.create_text(r["x"] + 8, r["y"] + 48, anchor="nw", width=r["w"] - 16, text=artist[:40], fill=MUTED, font=("Segoe UI", 8))
            for i, glyph in enumerate(["\u23ee", "\u23ef", "\u23ed"]):
                canvas.create_text(r["x"] + 20 + i * 22, r["y"] + r["h"] - 14, text=glyph, fill=FG, font=("Segoe UI", 11))
        elif r["name"] == "drop":
            canvas.create_text(r["x"] + r["w"] / 2, r["y"] + r["h"] / 2 + 6, text="drag here", fill=MUTED, font=("Segoe UI", 9))
    return rects
