"""Draws the snow (snow_sim.py) on every screen, as click-through windows owned by the cat.

SnowManager lives in the GUI thread. snow.start()/stop() are called from the cat's action worker
thread, so they only emit its signals; Qt queues them over to the GUI thread.
"""

from __future__ import annotations

import math
import time
from typing import Optional

from PySide6.QtCore import QObject, QPointF, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import (QBrush, QColor, QCursor, QGuiApplication, QPainter, QPainterPath,
                           QPen, QRadialGradient)
from PySide6.QtWidgets import QWidget

from .snow_sim import SnowSim, Settings

FADE_S = 1.6


class SnowLayer(QWidget):
    """One screen's worth of snow. Never takes a click or focus."""

    def __init__(self, screen, settings: Settings) -> None:
        flags = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                 | Qt.WindowType.Tool | Qt.WindowType.NoDropShadowWindowHint
                 | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus)
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.screen_ref = screen
        geo, avail = screen.geometry(), screen.availableGeometry()
        self.setGeometry(geo)
        ground = float(avail.bottom() + 1 - geo.top()) if avail.bottom() < geo.bottom() else float(geo.height())
        self.sim = SnowSim(geo.width(), geo.height(), ground, settings, seed=abs(hash(screen.name())) % 1000)
        self._last = time.monotonic()
        self._fade, self._fade_dir = 0.0, 1
        self.on_faded_out = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.setWindowOpacity(0.0)

    def start(self) -> None:
        self._fade_dir = 1
        self._last = time.monotonic()
        self.show()
        self.timer.start(int(1000 / self.sim.settings.fps))

    def fade_out(self) -> None:
        self._fade_dir = -1

    def _tick(self) -> None:
        now = time.monotonic()
        dt, self._last = now - self._last, now
        self._fade = min(1.0, max(0.0, self._fade + self._fade_dir * dt / FADE_S))
        self.setWindowOpacity(self._fade)
        if self._fade_dir < 0 and self._fade <= 0.0:
            self.timer.stop()
            self.hide()
            if self.on_faded_out:
                self.on_faded_out(self)
            return
        p = QCursor.pos() - self.geometry().topLeft()
        self.sim.disturb(p.x(), p.y())
        self.sim.step(dt)
        self.update()

    # ----- painting -----------------------------------------------------
    def paintEvent(self, _ev) -> None:
        s = self.sim
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        self._paint_drift(p, s)
        for prop in s.props:
            x, base = prop.x, s.ground_y - s.height_at(prop.x) + 5
            if prop.kind == "tree":
                self._paint_tree(p, s, x, base, prop)
            else:
                self._paint_snowman(p, x, base, prop)
        if s.settings.lights:
            self._paint_lights(p, s)
        p.setPen(Qt.PenStyle.NoPen)
        tiers = {1.1: 150, 1.4: 175, 1.8: 205, 2.3: 230, 2.9: 250}
        for f in s.flakes:
            p.setBrush(QColor(255, 255, 255, tiers.get(f.r, 220)))
            p.drawEllipse(QPointF(f.x, f.y), f.r, f.r)
        p.end()

    def _paint_drift(self, p: QPainter, s: SnowSim) -> None:
        if max(s.drift) < 0.4:
            return
        path = QPainterPath()
        path.moveTo(0, s.ground_y + 7)
        for i, h in enumerate(s.drift):
            path.lineTo(i * 4, s.ground_y - h)
        path.lineTo(s.cols * 4, s.ground_y + 7)
        path.closeSubpath()
        p.setBrush(QColor(246, 250, 255, 240))
        p.drawPath(path)
        p.setBrush(QColor(255, 255, 255, 255))                       # thin bright lip along the top
        edge = QPainterPath()
        edge.moveTo(0, s.ground_y + 7)
        for i, h in enumerate(s.drift):
            edge.lineTo(i * 4, s.ground_y - h)
        for i in range(s.cols - 1, -1, -1):
            edge.lineTo(i * 4, s.ground_y - max(0.0, s.drift[i] - 2.2))
        edge.closeSubpath()
        p.drawPath(edge)

    def _paint_tree(self, p: QPainter, s: SnowSim, x: float, base: float, prop) -> None:
        k = 0.9 * prop.size
        p.setBrush(QColor(92, 62, 38))
        p.drawRect(QRectF(x - 3 * k, base - 8 * k, 6 * k, 8 * k))
        depth = min(1.0, max(s.drift) / max(1.0, s.max_depth())) if s.settings.drifts > 0 else 0.0
        for i, (w, h) in enumerate(((30, 20), (24, 18), (17, 16))):
            top = base - 8 * k - sum(hh * 0.7 for _, hh in ((30, 20), (24, 18), (17, 16))[:i + 1]) * k
            path = QPainterPath()
            path.moveTo(x, top - h * 0.3 * k)
            path.lineTo(x - w * k, top + h * 0.7 * k)
            path.lineTo(x + w * k, top + h * 0.7 * k)
            path.closeSubpath()
            p.setBrush(QColor(28, 96, 58))
            p.drawPath(path)
            if depth > 0.05:
                cap = QPainterPath()
                cap.moveTo(x, top - h * 0.3 * k)
                cap.lineTo(x - w * k * (0.35 + 0.4 * depth), top + h * (0.1 + 0.2 * depth) * k)
                cap.lineTo(x + w * k * (0.35 + 0.4 * depth), top + h * (0.1 + 0.2 * depth) * k)
                cap.closeSubpath()
                p.setBrush(QColor(250, 252, 255, 235))
                p.drawPath(cap)
            for j in range(4):                                        # glowing tree lights
                bx = x + (j - 1.5) * w * k * 0.38
                by = top + h * 0.55 * k - abs(j - 1.5) * 1.2 * k
                self._glow(p, bx, by, 2.2 * k, s.bulbs[(i * 4 + j) % len(s.bulbs)].rgb if s.bulbs else (255, 200, 80),
                           0.6 + 0.4 * math.sin(s.t * 1.8 + i * 1.3 + j + prop.seed * 6))
        tip = base - 8 * k - 38 * k
        self._glow(p, x, tip, 3.4 * k, (255, 214, 90), 0.75 + 0.25 * math.sin(s.t * 2.3 + prop.seed * 9))

    def _paint_snowman(self, p: QPainter, x: float, base: float, prop) -> None:
        k = prop.size
        for r, cy in ((11, 11), (8.5, 28), (6.2, 41)):
            p.setBrush(QColor(250, 252, 255))
            p.drawEllipse(QPointF(x, base - cy * k), r * k, r * k)
        hy = base - 41 * k
        p.setBrush(QColor(30, 30, 36))
        p.drawEllipse(QPointF(x - 2 * k, hy - 1 * k), 0.9 * k, 0.9 * k)
        p.drawEllipse(QPointF(x + 2.4 * k, hy - 1 * k), 0.9 * k, 0.9 * k)
        p.drawRect(QRectF(x - 6 * k, hy - 8.5 * k, 12 * k, 2 * k))     # hat brim
        p.drawRect(QRectF(x - 3.6 * k, hy - 15 * k, 7.2 * k, 7 * k))   # hat
        p.setBrush(QColor(236, 120, 40))
        p.drawEllipse(QPointF(x + 5 * k, hy + 1.2 * k), 3 * k, 0.9 * k)  # carrot
        p.setBrush(QColor(200, 48, 52))
        p.drawRect(QRectF(x - 6 * k, hy + 5 * k, 12 * k, 2.6 * k))     # scarf

    def _paint_lights(self, p: QPainter, s: SnowSim) -> None:
        sway = s.wind() * 0.04
        p.setPen(QPen(QColor(30, 70, 45, 200), 1.2))
        prev: Optional[tuple] = None
        for b in s.bulbs:
            cur = (b.x + sway * (b.y / 30.0), b.y)
            if prev and abs(cur[0] - prev[0]) < 40:
                p.drawLine(QPointF(*prev), QPointF(*cur))
            prev = cur
        p.setPen(Qt.PenStyle.NoPen)
        for b in s.bulbs:
            self._glow(p, b.x + sway * (b.y / 30.0), b.y + 3, 3.0, b.rgb, 0.6 + 0.4 * math.sin(s.t * 1.6 + b.phase))

    @staticmethod
    def _glow(p: QPainter, x: float, y: float, r: float, rgb: tuple, level: float) -> None:
        g = QRadialGradient(QPointF(x, y), r * 4.2)
        g.setColorAt(0.0, QColor(rgb[0], rgb[1], rgb[2], int(150 * level)))
        g.setColorAt(1.0, QColor(rgb[0], rgb[1], rgb[2], 0))
        p.setBrush(QBrush(g))
        p.drawEllipse(QPointF(x, y), r * 4.2, r * 4.2)
        p.setBrush(QColor(min(255, rgb[0] + 70), min(255, rgb[1] + 70), min(255, rgb[2] + 70), int(255 * (0.5 + 0.5 * level))))
        p.drawEllipse(QPointF(x, y), r, r)


class SnowManager(QObject):
    turn_on = Signal()
    turn_off = Signal()

    def __init__(self, parent: Optional[QObject] = None, cfg: Optional[dict] = None) -> None:
        super().__init__(parent)
        self.settings = Settings.from_cfg(cfg)
        self.layers: list[SnowLayer] = []
        self.active = False
        self.turn_on.connect(self._on)
        self.turn_off.connect(self._off)

    def _on(self) -> None:
        if self.active:
            return
        app = QGuiApplication.instance()
        if app is None:
            return
        self.active = True
        for screen in app.screens():
            layer = SnowLayer(screen, self.settings)
            layer.on_faded_out = self._gone
            self.layers.append(layer)
            layer.start()

    def _off(self) -> None:
        self.active = False
        for layer in self.layers:
            layer.fade_out()

    def _gone(self, layer: SnowLayer) -> None:
        if layer in self.layers and not self.active:
            self.layers.remove(layer)
            layer.deleteLater()

    def shutdown(self) -> None:
        self.active = False
        for layer in self.layers:
            layer.timer.stop()
            layer.hide()
            layer.deleteLater()
        self.layers.clear()
