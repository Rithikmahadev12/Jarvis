"""Turn the snow on and off for the cat.

The snow is drawn by the cat itself (snow_fx.py, physics in snow_sim.py): click-through windows over
every screen. The manager is made on first use. start() and stop() are
called from the action worker thread, so they only emit signals that Qt delivers on the GUI thread.

Tune it with "snow": {"flakes": 1.0, "wind": 1.0, "drifts": 1.0, "lights": true, "trees": true,
"snowmen": true, "scale": 1.0, "fps": 30} in ~/.jarvis-cat.json.
"""

from __future__ import annotations

from typing import Optional

_manager = None


def attach(manager) -> None:
    global _manager
    _manager = manager


def detach() -> None:
    global _manager
    if _manager is not None:
        try:
            _manager.shutdown()
        except Exception:
            pass
    _manager = None


def _ensure():
    """Make the manager on first use. Called from the action worker thread, so the manager is moved to
    the GUI thread before anything is emitted; its slots then build the windows there."""
    global _manager
    if _manager is not None:
        return _manager
    try:
        from PySide6.QtGui import QGuiApplication
        from . import config, snow_fx
        app = QGuiApplication.instance()
        if app is None:
            return None
        m = snow_fx.SnowManager(None, (config.load().get("snow") or {}))
        m.moveToThread(app.thread())
        _manager = m
    except Exception:
        return None
    return _manager


def is_running() -> bool:
    return bool(_manager is not None and getattr(_manager, "active", False))


def start() -> tuple[bool, str]:
    if _ensure() is None:
        return False, "the snow only works while the cat is running"
    if is_running():
        return True, "The snow is already falling"
    _manager.turn_on.emit()
    return True, "Let it snow"


def stop() -> tuple[bool, str]:
    if _manager is None and _ensure() is None:
        return False, "the snow only works while the cat is running"
    if not is_running():
        return True, "The snow wasn't on"
    _manager.turn_off.emit()
    return True, "Snow off"
