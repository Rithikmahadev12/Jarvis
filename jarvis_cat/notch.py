"""
jarvis_cat/notch.py — the Windows notch.

A veylit-shaped island that drops out of the top of the screen when you say
"hey jarvis", and goes away when you turn it off. Veylit is SwiftUI for macOS so
this is a rebuild, not a port: the island, the slide, the tiles and the switch
all come across, the mac-only parts are swapped (AirDrop -> drag-in, Apple Music
-> SMTC, menu bar extras -> tray). See docs/VEYLIT-PARITY.md for the map.

Tkinter only, because the exe already ships it and a GDI/C# overlay would be a
second toolchain to sign. Transparency is a colour key on a borderless topmost
window: no alpha blending, so edges are hard — the round corners are drawn, not
blended.

The geometry functions carry no Tk so they test headless.
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass, field

# ── states ─────────────────────────────────────────────────────────────────────

HIDDEN = "hidden"
PEEK = "peek"
OPEN = "open"

# Named widths/heights per state, as a fraction of screen width then px.
_WIDTH = {HIDDEN: 0.0, PEEK: 0.16, OPEN: 0.30}
_PEEK_H = 34
_OPEN_H = 210
_MIN_W = 220
_MAX_W = 520
_TOP_INSET = 0
_SLIDE_MS = 220

TRANSPARENT = "#010203"  # colour key, never used in the UI itself


def smooth(t: float) -> float:
    """Ease in-out, clamped. veylit slides on a spring; this is close enough."""
    t = 0.0 if t < 0 else (1.0 if t > 1 else t)
    return t * t * (3 - 2 * t)


def size_for(screen_w: int, state: str) -> tuple[int, int]:
    w = int(round(screen_w * _WIDTH.get(state, 0.0)))
    w = max(_MIN_W, min(_MAX_W, w)) if state != HIDDEN else 0
    h = 0 if state == HIDDEN else (_PEEK_H if state == PEEK else _OPEN_H)
    return w, h


def geometry(screen_w: int, screen_h: int, state: str, progress: float = 1.0, from_state: str | None = None) -> dict:
    """Where the island sits. Centred, hard against the top, sliding by progress."""
    origin = from_state or HIDDEN
    w0, h0 = size_for(screen_w, origin)
    w1, h1 = size_for(screen_w, state)
    p = smooth(progress)
    w = int(round(w0 + (w1 - w0) * p))
    h = int(round(h0 + (h1 - h0) * p))
    x = int(round((screen_w - w) / 2))
    # Hidden means fully above the screen, not a sliver left over.
    y = _TOP_INSET - int(round(h * (1 - p))) if state == HIDDEN else _TOP_INSET - int(round((_OPEN_H - h) * 0))
    if state == HIDDEN:
        y = _TOP_INSET - int(round((h0 or 0) * p))
    return {"x": max(0, x), "y": y, "w": max(0, w), "h": max(0, h)}


def clamp_rect(rect: dict, screen_w: int, screen_h: int) -> dict:
    """Keep the island on screen even if a state is wider than the display."""
    w = min(rect["w"], screen_w)
    x = max(0, min(rect["x"], screen_w - w))
    h = min(rect["h"], screen_h)
    return {"x": x, "y": max(0, rect["y"]), "w": w, "h": h}


def slide_frames(screen_w: int, screen_h: int, from_state: str, to_state: str, steps: int = 8) -> list[dict]:
    return [geometry(screen_w, screen_h, to_state, i / steps, from_state) for i in range(steps + 1)]


# ── config ─────────────────────────────────────────────────────────────────────

DEFAULT_CONFIG = {
    "notch": {
        "enabled": True,
        "peek_ms": 1800,
        "autohide": True,
        "tiles": ["note", "clip", "media", "drop"],
    }
}


def config_path(root: str | None = None) -> str:
    root = root or os.environ.get("JARVIS_ROOT") or os.getcwd()
    return os.path.join(root, "jarvis.config.json")


def load_config(root: str | None = None) -> dict:
    path = config_path(root)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            cfg = json.load(fh)
    except (OSError, ValueError):
        cfg = {}
    notch = dict(DEFAULT_CONFIG["notch"])
    notch.update((cfg.get("notch") or {}))
    cfg["notch"] = notch
    return cfg


def save_config(cfg: dict, root: str | None = None) -> str:
    path = config_path(root)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)
    os.replace(tmp, path)
    return path


def set_enabled(on: bool, root: str | None = None) -> bool:
    cfg = load_config(root)
    cfg["notch"]["enabled"] = bool(on)
    save_config(cfg, root)
    return bool(on)


def is_enabled(root: str | None = None) -> bool:
    return bool(load_config(root)["notch"]["enabled"])


@dataclass
class IslandState:
    """What the window shows. Separated from Tk so it can be driven in tests."""

    state: str = HIDDEN
    tile: str | None = None
    media: dict = field(default_factory=dict)
    clips: list = field(default_factory=list)
    note: str = ""

    def show(self, state: str, tile: str | None = None) -> str:
        self.state = state
        if tile is not None:
            self.tile = tile
        return self.state

    def hide(self) -> str:
        self.state = HIDDEN
        return self.state


# ── window ─────────────────────────────────────────────────────────────────────

class NotchWindow:
    """Tk shell. Import-safe: tkinter is only touched when run()."""

    def __init__(self, root_dir: str | None = None):
        self.root_dir = root_dir
        self.model = IslandState()
        self._lock = threading.Lock()
        self._tk = None
        self._win = None
        self._canvas = None
        self._hide_job = None

    # --- lifecycle -------------------------------------------------------
    def run(self):  # pragma: no cover - needs a display
        import tkinter as tk

        self._tk = tk
        screen_w = self._win.winfo_screenwidth() if self._win else 0
        self._win = tk.Tk()
        self._win.overrideredirect(True)
        self._win.attributes("-topmost", True)
        try:
            self._win.attributes("-transparentcolor", TRANSPARENT)
        except tk.TclError:
            pass
        self._win.configure(bg=TRANSPARENT)
        self._canvas = tk.Canvas(self._win, bg=TRANSPARENT, highlightthickness=0)
        self._canvas.pack(fill="both", expand=True)
        self._draw()
        self._win.mainloop()

    def wake(self):  # pragma: no cover - needs a display
        """Called on the wake word: peek, then open if nobody dismissed it."""
        if not is_enabled(self.root_dir):
            return
        self._slide(PEEK)
        if self._tk:
            self._hide_job = self._tk.after(int(load_config(self.root_dir)["notch"]["peek_ms"]), self.open)

    def open(self, tile: str | None = None):  # pragma: no cover
        self._slide(OPEN, tile)

    def dismiss(self):  # pragma: no cover
        self._slide(HIDDEN)

    def _slide(self, state: str, tile: str | None = None):  # pragma: no cover
        with self._lock:
            from_state = self.model.state
            self.model.show(state, tile)
        for rect in slide_frames(self._screen_w(), self._screen_h(), from_state, state):
            self._place(rect)
            if self._tk:
                self._tk.update_idletasks()
                time.sleep(_SLIDE_MS / 1000 / 8)
        self._draw()

    def _screen_w(self) -> int:  # pragma: no cover
        return self._win.winfo_screenwidth() if self._win else 1920

    def _screen_h(self) -> int:  # pragma: no cover
        return self._win.winfo_screenheight() if self._win else 1080

    def _place(self, rect: dict):  # pragma: no cover
        rect = clamp_rect(rect, self._screen_w(), self._screen_h())
        if self._win:
            self._win.geometry(f"{rect['w']}x{rect['h']}+{rect['x']}+{rect['y']}")

    def _draw(self):  # pragma: no cover
        from .notch_cards import render

        if not self._canvas:
            return
        self._canvas.delete("all")
        render(self._canvas, self.model)


# ── tray / cli entry ──────────────────────────────────────────────────────────


def toggle() -> bool:
    return set_enabled(not is_enabled())


if __name__ == "__main__":  # pragma: no cover
    NotchWindow().run()
