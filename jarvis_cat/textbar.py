"""
jarvis_cat/textbar.py — a text bar to talk to Jarvis that is not the cat.

Its own window and its own process, the same way the island is: Tk wants its own
main loop and the app is Qt. One command per line on stdin, one line per event
on stdout, exactly like the island.

The look is the launcher everybody copies: a 420x52 panel, 12 px corners on an
antialiased bitmap, a near-black surface, a 1 px hairline that only brightens
when it has focus, a leading glyph, a borderless input, and an `esc` keycap on
the right. A reply grows the bar by a row underneath rather than squeezing in.
Show and hide fade on `-alpha` while sliding a few px, so it arrives instead of
appearing.

Two things this had to be rebuilt for: `delete("all")` on every redraw also
deleted the canvas window holding the Entry, which is why the bar used to come up
as a black slab with no input in it; and a DPI-unaware window gets bitmap-stretched
by Windows, which is why the text looked soft.
"""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading

from . import surface

SURFACE = "#111113"
HAIRLINE = "#26262d"
HAIRLINE_FOCUS = "#3a3a45"
TEXT = "#f2f2f5"
PLACEHOLDER = "#6a6b6c"
MUTED = "#8b8b95"
ACCENT = "#5b8cff"
KEYCAP = "#202027"
KEY = surface.KEY

WIDTH = 420
HEIGHT = 52
REPLY_H = 34              # the extra row a reply adds under the input
RADIUS = 12
PAD = 14
GLYPH = 12
KEYCAP_W = 28
TOP_FRAC = 0.56           # where it sits down the screen
MIN_W = 240
SLIDE = 8                 # px of travel during the fade

CREATE_NO_WINDOW = 0x08000000


def geometry(screen_w: int, screen_h: int, height: int = HEIGHT, scale: float = 1.0) -> dict:
    """Centred horizontally, a little below the middle. Never wider than the screen."""
    s = max(0.5, float(scale))
    w = min(int(round(WIDTH * s)), max(int(round(MIN_W * s)), int(screen_w) - int(40 * s))) if screen_w else int(round(WIDTH * s))
    h = int(round(height * s))
    x = int((screen_w - w) / 2)
    y = int(screen_h * TOP_FRAC)
    return {"x": max(0, x), "y": max(0, y), "w": max(0, w), "h": h}


def radius(scale: float = 1.0) -> int:
    return int(round(RADIUS * max(0.5, float(scale))))


def entry_rect(width: int, height: int = HEIGHT, scale: float = 1.0) -> dict:
    """Where the input sits: after the glyph, before the keycap."""
    s = max(0.5, float(scale))
    left = int(round((PAD + GLYPH + 12) * s))
    right = int(round(width - (PAD + KEYCAP_W + 14) * s))
    return {"x": left, "y": 0, "w": max(80, right - left), "h": int(round(20 * s))}


def keycap_rect(width: int, scale: float = 1.0) -> dict:
    s = max(0.5, float(scale))
    w = int(round(KEYCAP_W * s))
    return {"x": int(round(width - PAD * s - w)), "w": w, "h": int(round(18 * s))}


class TextBarWindow:
    """Tk shell. Import-safe: tkinter is only touched when run()."""

    def __init__(self) -> None:
        self._tk = None
        self._win = None
        self._canvas = None
        self._entry = None
        self._entry_item = None
        self._reply = ""
        self._jobs: queue.Queue = queue.Queue()
        self._running = True
        self._focused = False
        self._scale = 1.0
        self._height = HEIGHT
        self._anim: str | None = None

    # --- lifecycle ---------------------------------------------------------
    def run(self):  # pragma: no cover - needs a display
        import tkinter as tk

        surface.enable_dpi_awareness()
        self._tk = tk
        self._win = tk.Tk()
        self._scale = surface.scale_factor(self._win)
        self._win.overrideredirect(True)
        self._win.attributes("-topmost", True)
        try:
            self._win.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        try:
            self._win.attributes("-transparentcolor", KEY)
        except tk.TclError:
            pass
        self._win.configure(bg=KEY)
        self._canvas = tk.Canvas(self._win, bg=KEY, highlightthickness=0)
        self._canvas.pack(fill="both", expand=True)
        self._canvas.bind("<Button-1>", lambda _e: self._entry and self._entry.focus_force())
        self._win.bind("<Escape>", lambda _e: self.hide())

        self._entry = self._entry_widget()
        self._entry_item = self._canvas.create_window(0, 0, anchor="nw", window=self._entry)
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
    def _body_height(self) -> int:
        """Device px: the bar, plus the reply row when there is one."""
        base = HEIGHT + (REPLY_H if self._reply else 0)
        return int(round(base * self._scale))

    def _draw(self):  # pragma: no cover
        """Redraw the chrome only. The Entry is a canvas window and must survive.

        delete('all') is what broke this before: it removes the canvas window
        item that holds the Entry, so the input vanished on the first redraw.
        """
        c = self._canvas
        if c is None or self._win is None:
            return
        self._win.update_idletasks()
        w = int(self._win.winfo_width())
        h = self._body_height()
        if w <= 1:
            w = int(self._cur_rect().get("w", 0))
        c.delete("body")
        s = self._scale
        r = radius(s)

        img = surface.bitmap(c, w, h, (r, r, r, r), SURFACE,
                             HAIRLINE_FOCUS if self._focused else HAIRLINE, 1, KEY)
        if img is not None:
            c.create_image(0, 0, anchor="nw", image=img, tags="body")

        cy = int(round(HEIGHT * s / 2))
        pad = int(round(PAD * s))
        glyph = int(round(GLYPH * s))
        c.create_oval(pad, cy - glyph // 2, pad + glyph, cy + glyph // 2,
                      fill=ACCENT if self._focused else MUTED, outline="", tags="body")

        cap = keycap_rect(w, s)
        cap_img = surface.bitmap(c, cap["w"], cap["h"], (6 * s,) * 4, KEYCAP, None, 1, KEY)
        if cap_img is not None:
            c.create_image(cap["x"], cy - cap["h"] // 2, anchor="nw", image=cap_img, tags="body")
        c.create_text(cap["x"] + cap["w"] // 2, cy, text="esc", fill=MUTED,
                      font=("Segoe UI", 7), tags="body")

        if self._reply:
            c.create_text(pad, int(round((HEIGHT + 14) * s)), anchor="nw",
                          width=int(round(w - pad * 2)), text=self._reply[:400],
                          fill=MUTED, font=("Segoe UI", 9), tags="body")

        self._place_entry(w)
        if self._entry_item is not None:
            c.tag_raise(self._entry_item)

    def _place_entry(self, width: int | None = None):  # pragma: no cover
        if self._entry is None or self._canvas is None or self._win is None:
            return
        w = width if width and width > 1 else int(self._win.winfo_width())
        r = entry_rect(w, HEIGHT, self._scale)
        self._canvas.coords(self._entry_item, r["x"], int(round(HEIGHT * self._scale / 2 - r["h"] / 2)))
        self._canvas.itemconfigure(self._entry_item, width=r["w"], height=r["h"])

    def _cur_rect(self) -> dict:
        try:
            g = geometry(self._win.winfo_screenwidth(), self._win.winfo_screenheight(),
                         HEIGHT + (REPLY_H if self._reply else 0), self._scale)
        except Exception:
            g = {"x": 0, "y": 0, "w": int(WIDTH * self._scale), "h": self._body_height()}
        return g

    def _resize(self):  # pragma: no cover
        if self._win is None:
            return
        g = self._cur_rect()
        self._win.geometry(f"{g['w']}x{g['h']}+{g['x']}+{g['y']}")
        self._draw()

    def _animate(self, show: bool):  # pragma: no cover
        """Fade on -alpha with a small slide. Ease-out, ~160 ms, never blocks."""
        frames, dur = 10, 160
        g = self._cur_rect()
        self._anim = "in" if show else "out"
        if show:
            self._win.geometry(f"{g['w']}x{g['h']}+{g['x']}+{g['y'] - SLIDE}")
            self._win.deiconify()
            self._draw()

        def step(i: int):
            if self._win is None or self._anim is None:
                return
            t = min(1.0, i / frames)
            e = 1 - (1 - t) ** 3
            lead = 0.0 if show else t
            alpha = e if show else 1 - e
            dy = -SLIDE + int(round(SLIDE * e if show else SLIDE * lead))
            try:
                self._win.attributes("-alpha", round(alpha, 3))
            except Exception:
                pass
            if i <= frames:
                self._win.geometry(f"{g['w']}x{g['h']}+{g['x']}+{g['y'] + dy}")
            if i < frames:
                self._win.after(max(1, dur // frames), lambda: step(i + 1))
                return
            self._anim = None
            if show:
                self._win.geometry(f"{g['w']}x{g['h']}+{g['x']}+{g['y']}")
                try:
                    self._win.attributes("-alpha", 1.0)
                except Exception:
                    pass
            else:
                self._win.withdraw()
                self._echo("hidden")

        step(0)

    def show(self):  # pragma: no cover
        if self._win is None:
            return
        self._focused = True
        if self._entry is not None:
            self._entry.delete(0, "end")
        self._animate(True)
        if self._entry is not None:
            self._entry.focus_force()
            self._entry.focus_set()
        self._echo("shown")

    def hide(self):  # pragma: no cover
        if self._win is None:
            return
        self._focused = False
        self._draw()
        self._animate(False)

    def set_reply(self, text: str):  # pragma: no cover
        self._reply = (text or "").strip()
        if self._win is not None and self._win.state() == "normal":
            self._resize()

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
        s = self._scale
        entry = tk.Entry(self._win, bg=SURFACE, fg=TEXT, insertbackground=ACCENT,
                         relief="flat", highlightthickness=0, borderwidth=0,
                         font=("Segoe UI", int(round(11 * s))))
        entry.insert(0, "Ask Jarvis")
        entry.configure(fg=PLACEHOLDER)

        def focus_in(_e):
            if entry.get() == "Ask Jarvis":
                entry.delete(0, "end")
                entry.configure(fg=TEXT)
            self._focused = True
            self._draw()

        def focus_out(_e):
            if not entry.get():
                entry.insert(0, "Ask Jarvis")
                entry.configure(fg=PLACEHOLDER)
            self._focused = False
            self._draw()

        entry.bind("<FocusIn>", focus_in)
        entry.bind("<FocusOut>", focus_out)
        entry.bind("<Return>", lambda _e: self._submit())
        entry.bind("<Escape>", lambda _e: self.hide())
        self._entry = entry
        return entry


def main() -> int:  # pragma: no cover
    TextBarWindow().run()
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
        self.last_error = ""          # why _spawn gave up, so a caller can say it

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
            self.last_error = f"{type(exc).__name__}: {exc}"
            print(f"  textbar : could not start ({self.last_error})")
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
        if not self.supported:
            self.last_error = "the separate bar only exists on Windows"
            return False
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
