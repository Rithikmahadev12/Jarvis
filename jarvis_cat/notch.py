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

It runs in its own process (Tk wants its own main loop, the app is Qt) and takes
one command per line on stdin: show, open, hide, quit, refresh. Esc and a click
outside the island dismiss it, and it hides itself after autohide_ms unless the
pointer is resting on it.

The geometry and command functions carry no Tk so they test headless.
"""

from __future__ import annotations

import json
import os
import queue
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Optional

from . import surface

# ── states ─────────────────────────────────────────────────────────────────────

HIDDEN = "hidden"
PEEK = "peek"
OPEN = "open"

# Named widths/heights per state, as a fraction of screen width then px.
_WIDTH = {HIDDEN: 0.0, PEEK: 0.16, OPEN: 0.30}
_PEEK_H = 34
_OPEN_H = 268
_MIN_W = 220
_MAX_W = 520
_TOP_INSET = 0
_FRAMES = 26
_PEEK_MS = 180
_EXPAND_MS = 380
_COLLAPSE_MS = 320
_SLIDE_MS = _COLLAPSE_MS

TRANSPARENT = "#010203"  # colour key, never used in the UI itself

VK_LBUTTON = 0x01
VK_ESCAPE = 0x1B


def smooth(t: float) -> float:
    """Ease in-out, clamped. veylit slides on a spring; this is close enough."""
    t = 0.0 if t < 0 else (1.0 if t > 1 else t)
    return t * t * (3 - 2 * t)


def spring(t: float, back: float = 1.34) -> float:
    """Ease-out with a small overshoot: the rubbery settle the real ones have.

    Clamped to 0..1 so geometry stays inside the screen; the overshoot shows up
    as the tail of the curve bunching near the end, not as a jump.
    """
    t = 0.0 if t < 0 else (1.0 if t > 1 else t)
    u = t - 1.0
    value = 1.0 + (back + 1.0) * u ** 3 + back * u ** 2
    return max(0.0, min(1.0, value))


def size_for(screen_w: int, state: str, scale: float = 1.0) -> tuple[int, int]:
    """Width and height in device pixels. `scale` is the display DPI over 96.

    The height and the width clamps are logical px, so a 150% display gets 1.5x
    the pixels rather than the same window stretched by Windows.
    """
    s = max(0.5, float(scale))
    w = int(round(screen_w * _WIDTH.get(state, 0.0)))
    w = max(int(round(_MIN_W * s)), min(int(round(_MAX_W * s)), w)) if state != HIDDEN else 0
    h = 0 if state == HIDDEN else int(round((_PEEK_H if state == PEEK else _OPEN_H) * s))
    return w, h


def geometry(screen_w: int, screen_h: int, state: str, progress: float = 1.0,
             from_state: str | None = None, scale: float = 1.0) -> dict:
    """Where the island sits. Centred, hard against the top, sliding by progress."""
    origin = from_state or HIDDEN
    w0, h0 = size_for(screen_w, origin, scale)
    w1, h1 = size_for(screen_w, state, scale)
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


def slide_frames(screen_w: int, screen_h: int, from_state: str, to_state: str,
                 steps: int = 8, scale: float = 1.0) -> list[dict]:
    return [geometry(screen_w, screen_h, to_state, i / steps, from_state, scale)
            for i in range(steps + 1)]


def inside(rect: Optional[dict], x: int, y: int) -> bool:
    if not rect or rect["w"] <= 0 or rect["h"] <= 0:
        return False
    return rect["x"] <= x <= rect["x"] + rect["w"] and rect["y"] <= y <= rect["y"] + rect["h"]


def should_dismiss(rect: Optional[dict], x: int, y: int) -> bool:
    """A click at (x, y) landed outside the island, so the island gets out of the way."""
    return not inside(rect, x, y)


# ── spoken / typed commands ────────────────────────────────────────────────────

_ON = ("turn on", "show", "hide", "disable", "enable", "bring back", "open", "close")
_OFF_WORDS = ("turn off", "hide", "close", "disable")
_ON_WORDS = ("turn on", "show", "enable", "bring back", "open")

_NOTCH = re.compile(
    r"^(?:(?:hey |ok |okay )?jarvis[, ]+)?(?:please )?(turn on|turn off|show|hide|disable|enable|bring back|open|close)"
    r"(?: me)?(?: the| your)? notch(?: mode)?(?: please)?[.!]?$", re.I)


def parse_command(text: str) -> Optional[bool]:
    """True = turn the notch on, False = off, None = not about the notch."""
    m = _NOTCH.match((text or "").strip())
    if not m:
        return None
    verb = m.group(1).lower()
    if verb in _OFF_WORDS:
        return False
    if verb in _ON_WORDS:
        return True
    return None


# ── config ─────────────────────────────────────────────────────────────────────

DEFAULT_CONFIG = {
    "notch": {
        "enabled": True,
        "peek_ms": 1800,
        "autohide": True,
        "autohide_ms": 6000,
        "tiles": ["face", "camfx", "note", "clip", "media"],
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
        self._entry = None
        self._rect: dict | None = None
        self._rects: list[dict] = []
        self._timers: list[str] = []
        self._jobs: queue.Queue = queue.Queue()
        self._clicks: dict[str, bool] = {"esc": False, "lmb": False}
        self._running = True
        self._anim: dict | None = None
        self._scale = 1.0
        self.echo = True

    # --- lifecycle -------------------------------------------------------
    def run(self):  # pragma: no cover - needs a display
        import tkinter as tk

        # Before any window exists: a DPI-unaware process has its whole window
        # bitmap-stretched by Windows at 125% and up.
        surface.enable_dpi_awareness()
        self._tk = tk
        self._win = tk.Tk()
        self._scale = surface.scale_factor(self._win)
        self._win.overrideredirect(True)
        self._win.attributes("-topmost", True)
        try:
            self._win.attributes("-transparentcolor", TRANSPARENT)
        except tk.TclError:
            pass
        self._win.configure(bg=TRANSPARENT)
        self._canvas = tk.Canvas(self._win, bg=TRANSPARENT, highlightthickness=0)
        self._canvas.pack(fill="both", expand=True)
        self._canvas.bind("<Button-1>", self._click)
        self._win.bind("<Escape>", lambda _e: self.dismiss())
        self._draw()
        self._win.withdraw()

        threading.Thread(target=self._read_stdin, daemon=True).start()
        self._win.after(40, self._pump)
        self._win.after(60, self._poll_input)
        try:
            self._win.mainloop()
        finally:
            self._running = False

    def _read_stdin(self):  # pragma: no cover - needs the child process
        stream = sys.stdin
        if stream is None:                # windowed exe with no pipe attached
            return
        for line in stream:
            word = line.strip().lower()
            if word:
                self._jobs.put(word)
            if word == "quit":
                return

    def _pump(self):  # pragma: no cover
        """Drain stdin commands on the Tk thread."""
        if not self._running:
            return
        try:
            while True:
                word = self._jobs.get_nowait()
                if word == "quit":
                    self._close()
                    return
                if word in ("show", "wake"):
                    self.wake()
                elif word == "open":
                    self.open()
                elif word == "hide":
                    self.dismiss()
                elif word == "refresh":
                    self._draw()
        except queue.Empty:
            pass
        if self._running:
            self._win.after(40, self._pump)

    def _poll_input(self):  # pragma: no cover
        """Global Esc and left click, since a borderless window never holds focus."""
        if not self._running or self.model.state == HIDDEN:
            self._clicks.update(esc=self._down(VK_ESCAPE), lmb=self._down(VK_LBUTTON))
        else:
            esc = self._down(VK_ESCAPE)
            if esc and not self._clicks["esc"]:
                self.dismiss()
            lmb = self._down(VK_LBUTTON)
            if lmb and not self._clicks["lmb"]:
                if should_dismiss(self._rect, self._win.winfo_pointerx(), self._win.winfo_pointery()):
                    self.dismiss()
            self._clicks.update(esc=esc, lmb=lmb)
        if self._running:
            self._win.after(60, self._poll_input)

    @staticmethod
    def _down(vk: int) -> bool:  # pragma: no cover
        if not sys.platform.startswith("win"):
            return False
        try:
            import ctypes
            return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)
        except Exception:
            return False

    # --- states ----------------------------------------------------------
    def wake(self):  # pragma: no cover - needs a display
        """Called on the wake word: peek, then open if nobody dismissed it."""
        if not is_enabled(self.root_dir):
            return
        self._clear_timers()
        if not self._win.state() == "normal":
            self._win.deiconify()
        self._slide(PEEK, ms=_PEEK_MS)
        self._after(int(load_config(self.root_dir)["notch"]["peek_ms"]), self.open)

    def open(self, tile: str | None = None):  # pragma: no cover
        if self.model.state == HIDDEN:
            self._win.deiconify()
        self._slide(OPEN, tile, ms=_EXPAND_MS)
        self._schedule_autohide()

    def dismiss(self):  # pragma: no cover
        self._clear_timers()
        self._close_entry()
        if self.model.state == HIDDEN:
            return
        self._slide(HIDDEN, ms=_COLLAPSE_MS)
        if self._win:
            self._win.after(_COLLAPSE_MS + 40, self._park)

    def _park(self):  # pragma: no cover
        if self.model.state == HIDDEN and self._win:
            self._win.withdraw()

    def _schedule_autohide(self):  # pragma: no cover
        cfg = load_config(self.root_dir)["notch"]
        if not cfg.get("autohide", True):
            return
        self._clear_timers()
        self._after(int(cfg.get("autohide_ms", 6000)), self._maybe_hide)

    def _maybe_hide(self):  # pragma: no cover
        if self.model.state != OPEN or not self._win:
            return
        if inside(self._rect, self._win.winfo_pointerx(), self._win.winfo_pointery()):
            self._after(1200, self._maybe_hide)
            return
        self.dismiss()

    def _after(self, ms: int, fn):  # pragma: no cover
        if self._tk:
            self._timers.append(self._tk.after(int(ms), fn))

    def _clear_timers(self):  # pragma: no cover
        for job in self._timers:
            try:
                (self._tk or sys.modules["tkinter"]).after_cancel(job)
            except Exception:
                pass
        self._timers.clear()

    def _close(self):  # pragma: no cover
        if self._win:
            self._win.destroy()

    # --- drawing ---------------------------------------------------------
    def _slide(self, state: str, tile: str | None = None, ms: int | None = None):  # pragma: no cover
        """Animate to a state on after() frames. Never blocks the Tk loop.

        Tk has no compositor, so the window is stepped instead: 26 frames of a
        spring curve, each drawn and then scheduled. Peek, expand and collapse
        have their own timings.
        """
        with self._lock:
            from_state = self.model.state
        self.model.show(state, tile)
        if ms is None:
            ms = {PEEK: _PEEK_MS, OPEN: _EXPAND_MS, HIDDEN: _COLLAPSE_MS}.get(state, _EXPAND_MS)
        self._anim = {"from": from_state, "to": state, "i": 0, "n": _FRAMES, "ms": int(ms)}
        self._step()

    def _step(self):  # pragma: no cover
        a = self._anim
        if not a or not self._win:
            return
        p = spring(a["i"] / a["n"])
        rect = geometry(self._screen_w(), self._screen_h(), a["to"], p, a["from"], self._scale)
        self._place(rect)
        self._draw(rect)
        a["i"] += 1
        if a["i"] <= a["n"]:
            self._win.after(max(1, a["ms"] // a["n"]), self._step)
            return
        self._anim = None
        self._echo(a["to"])

    def _echo(self, state: str) -> None:  # pragma: no cover
        """Tell the host what is actually on screen. It cannot see the window."""
        if not self.echo:
            return
        line = {OPEN: "shown", PEEK: "peek", HIDDEN: "hidden"}.get(state)
        if not line:
            return
        try:
            sys.stdout.write(line + "\n")
            sys.stdout.flush()
        except Exception:
            pass

    def _screen_w(self) -> int:  # pragma: no cover
        return self._win.winfo_screenwidth() if self._win else 1920

    def _screen_h(self) -> int:  # pragma: no cover
        return self._win.winfo_screenheight() if self._win else 1080

    def _place(self, rect: dict):  # pragma: no cover
        rect = clamp_rect(rect, self._screen_w(), self._screen_h())
        if self._win:
            self._win.geometry(f"{rect['w']}x{rect['h']}+{rect['x']}+{rect['y']}")
            self._rect = rect

    def _draw(self, rect: dict | None = None):  # pragma: no cover
        from .notch_cards import render

        if not self._canvas:
            return
        self._canvas.delete("all")
        tiles = load_config(self.root_dir)["notch"].get("tiles") or []
        r = rect or self._rect or {}
        self._rects = render(self._canvas, self.model, int(r.get("w", 0)), int(r.get("h", 0)),
                             tiles, self._scale) or []

    # --- clicks ----------------------------------------------------------
    def _click(self, event):  # pragma: no cover
        from .notch_cards import hit_test

        if self.model.state == PEEK:
            self.open()
            return
        name = hit_test(event.x, event.y, self._rects)
        if not name:
            return
        self.model.tile = name
        if name == "note":
            self._open_entry()
        elif name == "clip":
            self._grab_clip()
        self._draw()
        self._schedule_autohide()

    def _grab_clip(self):  # pragma: no cover
        try:
            text = self._win.clipboard_get()
        except Exception:
            return
        text = (text or "").strip()
        if text:
            self.model.clips = ([text] + self.model.clips)[:5]

    def _open_entry(self):  # pragma: no cover
        if self._entry or not self._canvas:
            return
        self._close_entry()
        self._entry = self._tk.Entry(self._win, bg="#1b1b22", fg="#f2f2f5", insertbackground="#f2f2f5",
                                    relief="flat", font=("Segoe UI", 9))
        pad = 8
        w = max(120, (self._rect or {}).get("w", 300) - pad * 2)
        self._canvas.create_window(pad, 60, anchor="nw", window=self._entry, width=w, height=22)
        self._entry.insert(0, self.model.note)
        self._entry.focus_force()
        self._entry.bind("<Return>", lambda _e: self._save_note())
        self._entry.bind("<Escape>", lambda _e: self._close_entry())

    def _save_note(self):  # pragma: no cover
        if self._entry:
            self.model.note = self._entry.get()[:400]
        self._close_entry()
        self._draw()

    def _close_entry(self):  # pragma: no cover
        if self._entry:
            try:
                self._entry.destroy()
            except Exception:
                pass
            self._entry = None


# ── tray / cli entry ──────────────────────────────────────────────────────────


def toggle(root: str | None = None) -> bool:
    return set_enabled(not is_enabled(root), root)


def main() -> int:  # pragma: no cover
    NotchWindow().run()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
