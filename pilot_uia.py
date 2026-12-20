"""Clicking, done by name where possible.

Coordinate clicks die the moment a window moves, a page scrolls, or a DPI change
lands. So the default is: find the element through UI Automation, click its
bounds, then re-read to confirm it did something. Coordinates are the fallback,
used only when the accessibility tree has nothing to offer (canvas, games, some
Chromium surfaces).

Every injection stamps the hold lockout first, so Hold cannot mistake Jarvis's
own cursor for the human's.
"""

from __future__ import annotations

import os
import time

WINDOWS = os.name == "nt"

try:  # pragma: no cover - platform only
    import uiautomation as _uia  # type: ignore
except Exception:  # noqa: BLE001
    _uia = None

try:  # pragma: no cover
    import pyautogui as _gui  # type: ignore
except Exception:  # noqa: BLE001
    _gui = None

print = print  # keep linters quiet


class PilotError(Exception):
    pass


class Pilot:
    """One pilot per run. `hold` may be None for headless."""

    def __init__(self, hold=None, settle=0.25):
        self.hold = hold
        self.settle = settle
        self.last_method = None
        self.injections = 0

    # --------------------------------------------------------------- helpers

    def _stamp(self):
        if self.hold:
            self.hold.note_synthetic()
        if self.hold and self.hold.held:
            self.hold.wait_if_held(reason="pilot")
        self.injections += 1

    def _settle(self, factor=1.0):
        time.sleep(self.settle * factor)

    # -------------------------------------------------------------- finding

    def find(self, name=None, control_type=None, window=None):
        """Return an element or None. Never raises on a missing tree."""
        if _uia is None or not WINDOWS:
            return None
        root = None
        if window:
            try:
                root = _uia.WindowControl(searchDepth=2, Name=window)
                if not root.Exists(1, 0.2):
                    root = None
            except Exception:  # noqa: BLE001
                root = None
        scope = root or _uia.GetRootControl()
        try:
            if name:
                kwargs = {"searchDepth": 12, "Name": name}
                if control_type:
                    kwargs["ControlType"] = getattr(_uia.ControlType, control_type)
                return scope.Control(**kwargs)
            if control_type:
                found = scope.Control(ControlType=getattr(_uia.ControlType, control_type), searchDepth=12)
                return found
        except Exception:  # noqa: BLE001
            return None
        return None

    # ---------------------------------------------------------------- acting

    def click(self, name=None, control_type=None, window=None, xy=None, double=False):
        """Name first, coordinates only if asked. Returns how it happened."""
        if self.hold:
            self.hold.wait_if_held(reason="click")

        element = None if xy else self.find(name, control_type, window)
        if element is not None:
            try:
                self._stamp()
                if double:
                    element.DoubleClick(simulateMove=True)
                else:
                    element.Click(simulateMove=True)
                self.last_method = "uia"
                self._settle()
                return "uia"
            except Exception:  # noqa: BLE001 - tree moved between find and click
                element = None

        if xy is None and element is None and name:
            found = self.find(name, control_type, window)
            if found is None:
                raise PilotError(f"no element named {name!r} and no coordinates given")
            xy = self._center(found)

        if xy is None:
            raise PilotError(f"could not resolve {name!r}")

        if _gui is None:
            raise PilotError("pyautogui is not installed, so coordinate clicks are unavailable")
        self._stamp()
        _gui.click(xy[0], xy[1], clicks=2 if double else 1, interval=0.08)
        self.last_method = "coords"
        self._settle()
        return "coords"

    def type_text(self, text, name=None, xy=None, window=None, enter=False, clear=False):
        if self.hold:
            self.hold.wait_if_held(reason="typing")
        target = None if xy else self.find(name=name, window=window)
        self._stamp()
        if target is not None:
            try:
                target.Click(simulateMove=True)
            except Exception:  # noqa: BLE001
                pass
        elif xy and _gui:
            _gui.click(xy[0], xy[1])
        if clear and _gui:
            _gui.hotkey("ctrl", "a")
            _gui.press("delete")
        if _gui:
            _gui.typewrite(text, interval=0.02)
            if enter:
                _gui.press("enter")
        else:
            raise PilotError("pyautogui missing; cannot type")
        self._settle()

    def scroll(self, clicks=-3, xy=None):
        if _gui is None:
            raise PilotError("pyautogui missing; cannot scroll")
        self._stamp()
        if xy:
            _gui.moveTo(xy[0], xy[1])
        _gui.scroll(clicks)
        self._settle()

    def drag(self, start, end, duration=0.35):
        if _gui is None:
            raise PilotError("pyautogui missing; cannot drag")
        self._stamp()
        _gui.moveTo(*start)
        _gui.dragTo(end[0], end[1], duration=duration, button="left")
        self._settle()

    # ------------------------------------------------------------- confirming

    def wait_for(self, name=None, control_type=None, window=None, timeout=20.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.find(name, control_type, window) is not None:
                return True
            time.sleep(0.4)
        return False

    def _center(self, element):
        rect = element.BoundingRectangle
        return (int((rect.left + rect.right) / 2), int((rect.top + rect.bottom) / 2))


class NullPilot:
    """Headless: records the calls, does nothing."""

    def __init__(self):
        self.calls = []

    def _rec(self, what, **kw):
        self.calls.append((what, kw))

    def click(self, **kw):
        self._rec("click", **kw)
        return "uia"

    def type_text(self, text, **kw):
        self._rec("type", text=text, **kw)

    def scroll(self, **kw):
        self._rec("scroll", **kw)

    def drag(self, start, end, **kw):
        self._rec("drag", start=start, end=end, **kw)

    def wait_for(self, **kw):
        return True
