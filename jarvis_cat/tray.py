"""Tray icon, so there is still a way to control Jarvis when the cat is hidden."""

from __future__ import annotations

import os
import subprocess

from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon


def _icon() -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(QColor(0, 0, 0, 0))
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(0, 200, 255))
    p.drawEllipse(8, 8, 48, 48)
    p.end()
    return QIcon(pix)


def make_tray(app, ctrl) -> QSystemTrayIcon:
    tray = QSystemTrayIcon(_icon(), app)
    menu = QMenu()
    menu.addAction("Talk to Jarvis", ctrl.on_double_clap)
    menu.addAction("Show / hide the cat", lambda: ctrl.set_look(ctrl.ghost))
    launcher = os.environ.get("JARVIS_LAUNCHER")
    if launcher:
        def restart() -> None:
            env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
            subprocess.Popen([launcher, "--restarted"], env=env)
            ctrl.shutdown()
        menu.addAction("Update and restart", restart)
    menu.addAction("Quit", ctrl.shutdown)
    tray.setContextMenu(menu)
    tray.setToolTip("Jarvis")
    tray._menu = menu  # keep a reference
    tray.show()
    return tray
