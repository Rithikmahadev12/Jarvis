"""Global hotkeys, so a counter can be bumped while a game has the keyboard. Windows only.

RegisterHotKey is the polite way: no keyboard hook, no key logging. Windows tells us "hotkey 7 was
pressed" and nothing else. A registered combo is swallowed system-wide while it is registered, which is why
widgets default to Ctrl+Alt+F1..F8 and never to a bare letter.

RegisterHotKey must be called on the thread that reads the messages, so every request is queued to the one
listener thread. On other platforms Hotkeys is a harmless no-op and the widgets stay clickable.
"""

from __future__ import annotations

import queue
import sys
import threading
import time
from typing import Callable, Optional

from .widgetspec import MOD_NOREPEAT, parse_hotkey

SUPPORTED = sys.platform == "win32"

if SUPPORTED:
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.windll.user32
    WM_HOTKEY, PM_REMOVE = 0x0312, 0x0001


class Hotkeys(threading.Thread):
    """hk = Hotkeys(on_press); hk.start(); hk.register('ctrl+alt+f1', 'tag') ... hk.stop()

    on_press(tag) runs on the listener thread. Hand it to Qt through a signal, never touch widgets from it.
    """

    def __init__(self, on_press: Callable[[str], None],
                 on_failed: Optional[Callable[[str, str], None]] = None) -> None:
        super().__init__(daemon=True, name="jarvis-cat-hotkeys")
        self.on_press = on_press
        self.on_failed = on_failed or (lambda combo, why: None)
        self._jobs: "queue.Queue[tuple]" = queue.Queue()
        self._halt = threading.Event()
        self._next_id = 0xB000
        self._by_id: dict[int, str] = {}
        self._by_combo: dict[str, int] = {}

    # ---- called from any thread
    def register(self, combo: str, tag: str) -> bool:
        """Queue a registration. Returns False at once if the combo cannot be a hotkey at all."""
        if not SUPPORTED or not parse_hotkey(combo):
            return False
        self._jobs.put(("add", combo.lower(), tag))
        return True

    def unregister(self, combo: str) -> None:
        if SUPPORTED:
            self._jobs.put(("del", combo.lower(), ""))

    def stop(self) -> None:
        self._halt.set()

    # ---- listener thread
    def _do_add(self, combo: str, tag: str) -> None:
        if combo in self._by_combo:
            self._by_id[self._by_combo[combo]] = tag
            return
        mods, vk = parse_hotkey(combo)
        hid = self._next_id
        self._next_id += 1
        if _user32.RegisterHotKey(None, hid, mods | MOD_NOREPEAT, vk):
            self._by_id[hid], self._by_combo[combo] = tag, hid
        else:
            self.on_failed(combo, "another program already uses that key")

    def _do_del(self, combo: str) -> None:
        hid = self._by_combo.pop(combo, None)
        if hid is not None:
            _user32.UnregisterHotKey(None, hid)
            self._by_id.pop(hid, None)

    def run(self) -> None:
        if not SUPPORTED:
            return
        msg = wintypes.MSG()
        while not self._halt.is_set():
            try:
                while True:
                    op, combo, tag = self._jobs.get_nowait()
                    self._do_add(combo, tag) if op == "add" else self._do_del(combo)
            except queue.Empty:
                pass
            while _user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                if msg.message == WM_HOTKEY:
                    tag = self._by_id.get(int(msg.wParam))
                    if tag:
                        try:
                            self.on_press(tag)
                        except Exception:
                            pass
            time.sleep(0.015)
        for hid in list(self._by_id):
            _user32.UnregisterHotKey(None, hid)
        self._by_id.clear()
        self._by_combo.clear()
