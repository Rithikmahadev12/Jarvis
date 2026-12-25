"""
jarvis_cat/textbar.py — a text bar to talk to Jarvis that is not the cat.

Its own window and its own process, the same way the island is: Tk wants its own
main loop and the app is Qt. One command per line on stdin, one line per event
on stdout.

The look is the launcher everybody copies: a 620x64 panel, 12 px corners, a
near-black surface, a 1 px hairline that only brightens when it has focus, a
leading glyph, a borderless input, and an `esc` keycap on the right. It is a
solid colour, not blurred glass — Tk on Windows has no per-pixel alpha.
"""

from __future__ import annotations

import math
import os
import queue
import subprocess
import sys
import threading

SURFACE = "#111113"
HAIRLINE = "#26262d"
HAIRLINE_FOCUS = "#3a3a45"
TEXT = "#f2f2f5"
PLACEHOLDER = "#6a6b6c"
MUTED = "#8b8b95"
ACCENT = "#5b8cff"

WIDTH = 620
HEIGHT = 64
RADIUS = 12
PAD = 18
GLYPH = 16
TOP_FRAC = 0.56          # where it sits down the screen
MIN_W = 320
TRANSPARENT = "#010203"

CREATE_NO_WINDOW = 0x08000000


def geometry(screen_w: int, screen_h: int) -> dict:
    """Centred horizontally, a little below the middle. Never wider than the screen."""
    w = min(WIDTH, max(MIN_W, screen_w - 40)) if screen_w else WIDTH
    h = HEIGHT
    x = int((screen_w - w) / 2)
    y = int(screen_h * TOP_FRAC)
    return {"x": max(0, x), "y": max(0, y), "w": w, "h": h}


def radius() -> int:
    return RADIUS


def entry_rect(width: int) -> dict:
    """Where the input sits: after the glyph, before the keycap."""
    left = PAD + GLYPH + 12
    right = width - PAD - 46
    return {"x": left, "y": 0, "w": max(80, right - left), "h": HEIGHT}


def _round_rect(canvas, x, y, w, h, r, **kw):
    r = max(0, min(r, w / 2, h / 2))
    pts = []
    for cx, cy, start in ((x + w - r, y + r, -90), (x + w - r, y + h - r, 0),
                          (x + r, y + h - r, 90), (x + r, y + r, 180)):
        for i in range(5):
            a = math.radians(start + 18 * i)
            pts += [cx + r * math.cos(a), cy + r * math.sin(a)]
    return canvas.create_polygon(pts, smooth=True, **kw)


class TextBarWindow:
    """Tk shell. Import-safe: tkinter is only touched when run()."""

    def __init__(self) -> None:
        self._tk = None
        self._win = None
        self._canvas = None
        self._entry = None
        self._reply = ""
        self._jobs: queue.Queue = queue.Queue()
        self._running = True
        self._focused = False

    # --- lifecycle ---------------------------------------------------------
    def run(self):  # pragma: no cover - needs a display
        import tkinter as tk

        self._tk = tk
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
        self._canvas.bind("<Button-1>", lambda _e: self._entry and self._entry.focus_force())
        self._win.bind("<Escape>", lambda _e: self.hide())
        entry = self._entry_widget()
        self._entry_window = self._canvas.create_window(0, 0, anchor="nw", window=entry,
                                                        width=300, height=20)
        self._win.withdraw()
        threading.Thread(target=self._read_stdin, daemon=True).start()
        self._win.after(40, self._pump)
        try:
            self._win.mainloop()
        finally:
            self._running = False

    def _read_stdin(self):  # pragma: no cover
        stream = sys.stdin
        if stream is None:
            return
        for line in stream:
            word = line.strip()
            if word:
                self._jobs.put(word)
            if word == "quit":
                return

    def _pump(self):  # pragma: no cover
        if not self._running:
            return
        try:
            while True:
                word = self._jobs.get_nowait()
                low = word.lower()
                if low == "quit":
                    self._win.destroy()
                    return
                if low in ("show", "open"):
                    self.show()
                elif low == "hide":
                    self.hide()
                elif low.startswith("reply "):
                    self.set_reply(word[6:])
        except queue.Empty:
            pass
        if self._running:
            self._win.after(40, self._pump)

    # --- window ------------------------------------------------------------
    def _build(self):  # pragma: no cover
        self._draw()

    def _draw(self, reply: str | None = None):  # pragma: no cover
        c = self._canvas
        if c is None:
            return
        w, h = self._win.winfo_width(), self._win.winfo_height()
        c.delete("all")
        _round_rect(c, 0, 0, w - 1, h - 1, RADIUS, fill=SURFACE,
                    outline=HAIRLINE_FOCUS if self._focused else HAIRLINE)
        cy = h // 2
        c.create_oval(PAD, cy - GLYPH // 2, PAD + GLYPH, cy + GLYPH // 2,
                      fill=ACCENT if self._focused else MUTED, outline="")
        c.create_text(w - PAD, cy, anchor="e", text="esc", fill=MUTED, font=("Segoe UI", 8))
        if reply:
            c.create_text(PAD + GLYPH + 12, h - 12, anchor="w", text=reply[:90],
                          fill=MUTED, font=("Segoe UI", 8))
        self._place_entry()

    def _place_entry(self):  # pragma: no cover
        if self._entry is None or self._canvas is None:
            return
        w = self._win.winfo_width()
        r = entry_rect(w)
        self._canvas.coords(self._entry_window, r["x"], HEIGHT // 2 - 10)
        self._canvas.itemconfigure(self._entry_window, width=r["w"], height=20)

    def show(self):  # pragma: no cover
        if self._win is None:
            return
        self._win.deiconify()
        g = geometry(self._win.winfo_screenwidth(), self._win.winfo_screenheight())
        self._win.geometry(f"{g['w']}x{g['h']}+{g['x']}+{g['y']}")
        self._build()
        self._focused = True
        if self._entry is not None:
            self._entry.delete(0, "end")
            self._entry.focus_force()
            self._entry.focus_set()
        self._echo("shown")

    def hide(self):  # pragma: no cover
        if self._win is None:
            return
        self._win.withdraw()
        self._focused = False
        self._echo("hidden")

    def set_reply(self, text: str):  # pragma: no cover
        self._reply = (text or "").strip()
        if self._win is not None and self._win.state() == "normal":
            self._draw(self._reply)

    def _submit(self):  # pragma: no cover
        if self._entry is None:
            return
        text = self._entry.get().strip()
        if not text:
            return
        self._entry.delete(0, "end")
        self._echo(f"submit {text}")

    def _echo(self, line: str) -> None:
        try:
            sys.stdout.write(line + "\n")
            sys.stdout.flush()
        except Exception:
            pass

    def _entry_widget(self):  # pragma: no cover
        tk = self._tk
        entry = tk.Entry(self._win, bg=SURFACE, fg=TEXT, insertbackground=TEXT,
                         relief="flat", highlightthickness=0, borderwidth=0,
                         font=("Segoe UI", 13))
        entry.insert(0, "Ask Jarvis")
        entry.configure(fg=PLACEHOLDER)

        def focus_in(_e):
            if entry.get() == "Ask Jarvis":
                entry.delete(0, "end")
                entry.configure(fg=TEXT)
            self._focused = True
            self._draw(self._reply)

        def focus_out(_e):
            if not entry.get():
                entry.insert(0, "Ask Jarvis")
                entry.configure(fg=PLACEHOLDER)
            self._focused = False
            self._draw(self._reply)

        entry.bind("<FocusIn>", focus_in)
        entry.bind("<FocusOut>", focus_out)
        entry.bind("<Return>", lambda _e: self._submit())
        entry.bind("<Escape>", lambda _e: self.hide())
        self._entry = entry
        return entry


def main() -> int:  # pragma: no cover
    bar = TextBarWindow()
    bar.run()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())


# ── the Qt side ───────────────────────────────────────────────────────────────

class TextBarHost:
    """Owns the bar process and carries its lines to and from the controller."""

    def __init__(self, root_dir: str | None = None, on_submit=None, on_reply=None) -> None:
        self.root_dir = root_dir or os.environ.get("JARVIS_ROOT") or os.getcwd()
        self.on_submit = on_submit
        self.on_reply = on_reply
        self.proc: subprocess.Popen | None = None
        self._shown = False

    @property
    def supported(self) -> bool:
        return sys.platform.startswith("win")

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _spawn(self) -> bool:
        if not self.supported:
            return False
        if self.alive():
            return True
        if getattr(sys, "frozen", False):
            args = [sys.executable, "--textbar-child"]
        else:
            args = [sys.executable, "-m", "jarvis_cat.textbar"]
        env = {**os.environ, "JARVIS_ROOT": self.root_dir}
        try:
            self.proc = subprocess.Popen(
                args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, bufsize=1, env=env,
                creationflags=CREATE_NO_WINDOW if self.supported else 0)
        except OSError as exc:
            print(f"  textbar : could not start ({type(exc).__name__}: {exc})")
            self.proc = None
            return False
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
        return True

    def _read(self, proc: subprocess.Popen) -> None:
        stream = proc.stdout
        if stream is None:
            return
        try:
            for line in stream:
                text = (line or "").strip()
                low = text.lower()
                if low == "shown":
                    self._shown = True
                elif low == "hidden":
                    self._shown = False
                elif low.startswith("submit "):
                    if self.on_submit:
                        self.on_submit(text[7:])
        except (OSError, ValueError):
            pass

    def send(self, line: str) -> None:
        if not self.alive() or self.proc is None or self.proc.stdin is None:
            return
        try:
            self.proc.stdin.write(line + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError):
            self.proc = None

    def open(self) -> bool:
        if not self._spawn():
            return False
        self.send("show")
        self._shown = True
        return True

    def hide(self) -> None:
        self.send("hide")
        self._shown = False

    def reply(self, text: str) -> None:
        if self.alive() and self._shown:
            self.send("reply " + " ".join((text or "").split())[:400])

    def visible(self) -> bool:
        return self.alive() and self._shown

    def stop(self) -> None:
        self.send("quit")
        proc, self.proc = self.proc, None
        if proc is None:
            return
        try:
            proc.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            proc.terminate()
