"""Tray icon, so there is still a way to control Jarvis when the cat is hidden."""

from __future__ import annotations

import os
import subprocess

from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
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

    def summon_bar() -> None:
        if not ctrl.pet.isVisible():
            ctrl.summon()
        ctrl.open_bar()

    menu.addAction("Talk to Jarvis", ctrl.on_double_clap)
    menu.addAction("Type to Jarvis", summon_bar)
    menu.addAction("Show / hide the cat", lambda: ctrl.set_look(ctrl.ghost))
    menu.addSeparator()

    launcher = os.environ.get("JARVIS_LAUNCHER")
    if launcher:
        def restart() -> None:
            env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
            subprocess.Popen([launcher, "--restarted"], env=env)
            ctrl.shutdown()
        menu.addAction("Update and restart", restart)
    menu.addAction("Quit", ctrl.shutdown)

    # The notch switch is built last so it can be rebuilt in place: the same
    # switch is reachable by voice, so the label has to keep up with it.
    notch_holder: dict = {}

    def refresh() -> None:
        old = notch_holder.get("act")
        if old is not None:
            menu.removeAction(old)
        act = QAction("Turn the notch off" if ctrl.notch.enabled() else "Turn the notch on", menu)
        act.triggered.connect(ctrl.toggle_notch)
        notch_holder["act"] = act
        menu.insertAction(menu.actions()[3], act)      # straight under the first separator

    refresh()
    menu.aboutToShow.connect(refresh)
    tray.setContextMenu(menu)
    tray.setToolTip("Jarvis")
    tray._menu = menu  # keep a reference
    tray.show()
    return tray
