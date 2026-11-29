"""What is the user looking at right now? Best effort, never raises."""

from __future__ import annotations

import shutil
import subprocess
import sys


def _run(cmd: list, timeout: float = 1.5) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return out.stdout.strip() if out.returncode == 0 else ""
    except Exception:
        return ""


def active_window_title() -> str:
    try:
        if sys.platform == "win32":
            import ctypes
            user32 = ctypes.windll.user32
            hwnd = user32.GetForegroundWindow()
            n = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            return buf.value.strip()
        if sys.platform == "darwin":
            app = _run(["osascript", "-e",
                        'tell application "System Events" to get name of first application process whose frontmost is true'])
            win = _run(["osascript", "-e",
                        'tell application "System Events" to tell (first application process whose frontmost is true) to get name of front window'])
            return f"{win} ({app})" if win and app else (app or win)
        if shutil.which("xdotool"):
            return _run(["xdotool", "getactivewindow", "getwindowname"])
    except Exception:
        pass
    return ""
