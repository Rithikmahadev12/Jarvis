"""The cat's own hands: focus the window you were in and type into it. Windows only.

Nothing here runs without the user pressing Send on an approval card.
"""

from __future__ import annotations

import re
import sys
import time
from typing import Optional

SUPPORTED = sys.platform == "win32"
MAX_LEN = 600

_WHO_VERBS = r"(?:text|message|msg|dm)"
_DIRECT_VERBS = r"(?:send|type|write|say|reply|text|message|msg|dm)"
_RECIPIENT = r"(?:this person|that person|them|him|her|[\w.\-@]+?(?=:|\s))"
_WHO_RE = re.compile(
    rf"^(?:please\s+|can you\s+|go\s+)?{_WHO_VERBS}\s+(?P<who>{_RECIPIENT}):?\s+"
    rf"(?:(?:saying|that says|with|to say)\s+)?(?P<msg>.+)$", re.I)
_DIRECT_RE = re.compile(
    rf"^(?:please\s+|can you\s+|go\s+)?{_DIRECT_VERBS}\s+(?:(?:saying|that says|with)\s+)?(?P<msg>.+)$", re.I)
_NOT_A_SEND = re.compile(r"\b(email|e-mail|mail|summary|summarize|report|essay|code|script|file)\b", re.I)


def parse_send(text: str) -> Optional[tuple]:
    """'text this person hi' -> ('this person', 'hi'). None if it is not a send request."""
    text = (text or "").strip().rstrip(".")
    if not text or len(text) > MAX_LEN or text.startswith("@") or _NOT_A_SEND.search(text):
        return None
    m = _WHO_RE.match(text)
    if m:
        who, msg = m.group("who").strip(), m.group("msg").strip()
    else:
        m = _DIRECT_RE.match(text)
        if not m:
            return None
        who, msg = "", m.group("msg").strip()
    if who.lower() == "me":
        return None
    msg = msg.strip("\"'").strip()
    return (who, msg) if msg else None


if SUPPORTED:
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.windll.user32
    KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x0002, 0x0004
    VK_RETURN, VK_SHIFT = 0x0D, 0x10
    INPUT_KEYBOARD = 1

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

    def _send(vk: int = 0, scan: int = 0, flags: int = 0) -> None:
        inp = _INPUT(INPUT_KEYBOARD, _INPUTUNION(ki=_KEYBDINPUT(vk, scan, flags, 0, 0)))
        _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))

    def foreground_window() -> int:
        return int(_user32.GetForegroundWindow() or 0)

    def focus_window(hwnd: int) -> bool:
        if not hwnd or not _user32.IsWindow(hwnd):
            return False
        if _user32.IsIconic(hwnd):
            _user32.ShowWindow(hwnd, 9)          # SW_RESTORE
        _user32.SetForegroundWindow(hwnd)
        time.sleep(0.25)
        return foreground_window() == hwnd

    def _tap(vk: int) -> None:
        _send(vk)
        _send(vk, flags=KEYEVENTF_KEYUP)

    def _type_chars(text: str) -> None:
        for ch in text:
            if ch == "\n":
                _send(VK_SHIFT)
                _tap(VK_RETURN)
                _send(VK_SHIFT, flags=KEYEVENTF_KEYUP)
                continue
            raw = ch.encode("utf-16-le")
            for i in range(0, len(raw), 2):
                unit = int.from_bytes(raw[i:i + 2], "little")
                _send(0, unit, KEYEVENTF_UNICODE)
                _send(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)
            time.sleep(0.008)

    def type_into(hwnd: int, text: str, press_enter: bool) -> tuple:
        """Focus hwnd, type text, optionally press Enter. Returns (ok, message)."""
        if not focus_window(hwnd):
            return False, "couldn't switch back to that window"
        _type_chars(text[:MAX_LEN])
        if press_enter:
            time.sleep(0.12)
            _tap(VK_RETURN)
        return True, "sent" if press_enter else "typed"
else:
    def foreground_window() -> int:
        return 0

    def type_into(hwnd: int, text: str, press_enter: bool) -> tuple:
        return False, "typing into other apps is only built for Windows so far"
