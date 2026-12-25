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


def menu_items(ctrl) -> list[str]:
    """The menu, in order, minus the labels that depend on live state."""
    items = ["Talk to Jarvis", "Type to Jarvis", "Show / hide the cat"]
    if os.environ.get("JARVIS_LAUNCHER"):
        items.append("Update and restart")
    items.append("Quit")
    return items


def make_tray(app, ctrl) -> QSystemTrayIcon:
    tray = QSystemTrayIcon(_icon(), app)
    menu = QMenu()

    def summon_bar() -> None:
        if not ctrl.pet.isVisible():
            ctrl.summon()

    menu.addAction("Talk to Jarvis", ctrl.on_double_clap)
    bar_act = QAction("Type to Jarvis", menu)
    bar_act.triggered.connect(ctrl.open_textbar)
    menu.addAction(bar_act)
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

    # The notch switch is rebuilt in place on every open: the same switch is
    # reachable by voice, and the label follows the island, not the config.
    holder: dict = {"act": None, "sep": menu.actions()[3]}

    def refresh() -> None:
        old = holder.get("act")
        if old is not None:
            menu.removeAction(old)
        act = QAction(ctrl.notch.menu_label(), menu)
        act.triggered.connect(ctrl.toggle_notch)
        holder["act"] = act
        menu.insertAction(holder["sep"], act)

    refresh()
    menu.aboutToShow.connect(refresh)
    tray.setContextMenu(menu)
    tray.setToolTip("Jarvis")
    tray._menu = menu  # keep a reference
    tray.show()
    return tray
