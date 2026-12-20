"""On-screen drawing that never eats a click.

The window is WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST, so Windows skips
it at hit-test time: an arrow drawn across the KeyCDN form still lets the form
take the click. Colour-key transparency means only the strokes are visible.
"""

from __future__ import annotations

import os
import threading
import time

WINDOWS = os.name == "nt"

WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080

GWL_EXSTYLE = -20
COLOR_KEY = "#010203"  # nothing else on screen is this colour


class Overlay:
    def __init__(self, hold=None):
        self.hold = hold
        self.flags = 0
        self.root = None
        self.canvas = None
        self._thread = None
        self._queue: list[tuple] = []
        self._alive = False

    # ------------------------------------------------------------------ api

    def start(self):
        if not WINDOWS or self._alive:
            return False
        self._alive = True
        self._thread = threading.Thread(target=self._run, name="overlay", daemon=True)
        self._thread.start()
        deadline = time.time() + 5
        while time.time() < deadline and self.root is None:
            time.sleep(0.05)
        return self.root is not None

    def stop(self):
        self._alive = False
        if self.root:
            try:
                self.root.after(0, self.root.destroy)
            except Exception:  # noqa: BLE001
                pass

    def arrow(self, x1, y1, x2, y2, colour="#ff2d55", width=4):
        self._queue.append(("arrow", (x1, y1, x2, y2, colour, width)))

    def circle(self, x, y, r=26, colour="#ffcc00", width=3):
        self._queue.append(("circle", (x, y, r, colour, width)))

    def label(self, x, y, text, colour="#ffffff"):
        self._queue.append(("label", (x, y, text, colour)))

    def clear(self):
        self._queue.append(("clear", ()))

    # -------------------------------------------------------------- internals

    def _run(self):
        import tkinter as tk

        root = tk.Tk()
        self.root = root
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        root.geometry(f"{sw}x{sh}+0+0")

        canvas = tk.Canvas(root, width=sw, height=sh, bg=COLOR_KEY, highlightthickness=0)
        canvas.pack()
        self.canvas = canvas

        root.update_idletasks()
        self.flags = self._make_click_through(root)
        try:
            root.attributes("-transparentcolor", COLOR_KEY)
        except tk.TclError:
            pass

        def pump():
            while self._queue:
                kind, args = self._queue.pop(0)
                try:
                    if kind == "arrow":
                        x1, y1, x2, y2, colour, width = args
                        canvas.create_line(x1, y1, x2, y2, fill=colour, width=width, arrow=tk.LAST)
                    elif kind == "circle":
                        x, y, r, colour, width = args
                        canvas.create_oval(x - r, y - r, x + r, y + r, outline=colour, width=width)
                    elif kind == "label":
                        x, y, text, colour = args
                        canvas.create_text(x, y, text=text, fill=colour, anchor="sw",
                                           font=("Segoe UI", 13, "bold"))
                    elif kind == "clear":
                        canvas.delete("all")
                except tk.TclError:
                    return
            if self._alive:
                root.after(60, pump)

        root.after(60, pump)
        try:
            root.mainloop()
        finally:
            self._alive = False
            self.root = None

    def _make_click_through(self, root) -> int:
        import ctypes

        hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
        style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        new_style = style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW
        ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_style)
        root.attributes("-topmost", True)
        return new_style


def click_through_ok(flags: int) -> bool:
    """The one assertion that matters: hit-testing is off."""
    return bool(flags & WS_EX_TRANSPARENT) and bool(flags & WS_EX_LAYERED)


class NullOverlay:
    """Headless stand-in so adapters can draw without caring."""

    def start(self):
        return False

    def stop(self):
        pass

    def arrow(self, *a, **k):
        pass

    def circle(self, *a, **k):
        pass

    def label(self, *a, **k):
        pass

    def clear(self):
        pass
