"""The cat's window: animation, tap to teleport, hold to shut down."""

from __future__ import annotations

import math
import random
import time

from PySide6.QtCore import (QAbstractAnimation, QEasingCurve, QPoint, QPointF, QRect, QRectF,
                            QTimer, QVariantAnimation, Qt, Signal)
from PySide6.QtGui import (QRegion, QColor, QConicalGradient, QGuiApplication, QPainter, QPainterPath,
                           QPen, QRadialGradient)
from PySide6.QtWidgets import QWidget

from .sprite import draw_cat

W, H = 200, 210
CAT_SIZE = 160
CX, CY = 100, 108
HIT_RX, HIT_RY = 58, 64
PORTAL_Y = CY + 66           # centre line of the portal, window coords
PORTAL_RX, PORTAL_RY = 74, 19
SINK_MAX = 150.0             # pixels the cat drops to be fully inside the portal
PEEK = 0.52                  # sink amount where head and shades poke out


class PetWindow(QWidget):
    tapped = Signal()
    hold_started = Signal()
    hold_cancelled = Signal()
    held = Signal()
    context_requested = Signal(QPoint)
    moved_to = Signal()          # fired after every landing, so panels can follow

    def __init__(self, tap_ms: int = 350, hold_ms: int = 1400) -> None:
        flags = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                 | Qt.WindowType.Tool | Qt.WindowType.NoDropShadowWindowHint)
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.setFixedSize(W, H)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self.tap_ms, self.hold_ms = tap_ms, hold_ms
        self.ghost = False           # True = invisible anchor for the panels, no cat
        self.state = "idle"
        self._t0 = time.monotonic()
        self._scale, self._rot, self._opacity = 1.0, 0.0, 1.0
        self._blink = 0.0
        self._next_blink = time.monotonic() + 2.5
        self._twitch = 0.0
        self._talk_until = 0.0
        self._work_until = 0.0
        self._sleeping = False
        self._busy = False
        self._portal = 0.0         # 0 closed .. 1 fully open
        self._sink = 0.0           # 0 standing .. 1 hidden inside the portal
        self._particles: list[list[float]] = []   # x, y, vx, vy, life
        self._anims: list[QVariantAnimation] = []

        self._pressing = False
        self._press_at = 0.0
        self._hold_p = 0.0
        self._hold_started_sent = False
        self._hold_fired = False
        self._shake = 0.0
        self._hold_timer = QTimer(self)
        self._hold_timer.setInterval(16)
        self._hold_timer.timeout.connect(self._hold_tick)

        self._frame = QTimer(self)
        self._frame.setInterval(33)
        self._frame.timeout.connect(self._tick)

    # ----- geometry helpers -------------------------------------------------
    def cat_rect(self) -> QRect:
        return QRect(self.x() + CX - 62, self.y() + CY - 70, 124, 136)

    def _random_spot(self) -> QPoint:
        screens = QGuiApplication.screens() or [QGuiApplication.primaryScreen()]
        here = self.pos()
        best = None
        for _ in range(12):
            screen = random.choices(screens, weights=[s.availableGeometry().width() for s in screens])[0]
            g = screen.availableGeometry()
            pt = QPoint(random.randint(g.left() + 16, max(g.left() + 16, g.right() - W - 16)),
                        random.randint(g.top() + 16, max(g.top() + 16, g.bottom() - H - 16)))
            best = pt
            if (pt - here).manhattanLength() > 320:
                break
        return best

    def default_spot(self) -> QPoint:
        g = QGuiApplication.primaryScreen().availableGeometry()
        return QPoint(g.right() - W - 40, g.bottom() - H - 20)

    def set_ghost(self, on: bool) -> None:
        self.ghost = on
        if on:
            self._frame.stop()
            self.setMask(QRegion(0, 0, 1, 1))     # nothing to see, clicks pass through
        else:
            self.clearMask()
            self._scale = 1.0
            if self.isVisible():
                self._frame.start()
        self.update()

    # ----- state ------------------------------------------------------------
    def talk(self, seconds: float = 2.0) -> None:
        self._talk_until = time.monotonic() + seconds

    def set_working(self, on: bool, seconds: float = 0.0) -> None:
        self._work_until = (time.monotonic() + seconds) if on and seconds else (1e18 if on else 0.0)

    def set_sleeping(self, on: bool) -> None:
        self._sleeping = on

    # ----- animation plumbing -----------------------------------------------
    def _anim(self, start: float, end: float, ms: int, setter, curve, done=None) -> None:
        a = QVariantAnimation(self)
        a.setStartValue(float(start))
        a.setEndValue(float(end))
        a.setDuration(ms)
        a.setEasingCurve(curve)
        a.valueChanged.connect(lambda v: setter(float(v)))
        if done:
            a.finished.connect(done)
        a.finished.connect(lambda: self._anims.remove(a) if a in self._anims else None)
        self._anims.append(a)
        a.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)

    def _set_scale(self, v: float) -> None:
        self._scale = v
        self.update()

    def _set_portal(self, v: float) -> None:
        self._portal = v

    def _set_sink(self, v: float) -> None:
        self._sink = v

    def _set_rot(self, v: float) -> None:
        self._rot = v

    def _burst(self, n: int = 22) -> None:
        for _ in range(n):
            ang = random.uniform(0, math.tau)
            speed = random.uniform(40, 150)
            self._particles.append([CX, CY, math.cos(ang) * speed, math.sin(ang) * speed, 1.0])

    def _tick(self) -> None:
        now = time.monotonic()
        t = now - self._t0
        if now >= self._next_blink:
            self._blink = 1.0
            self._next_blink = now + random.uniform(2.0, 5.5)
            if random.random() < 0.35:
                self._twitch = 1.0
        self._blink = max(0.0, self._blink - 0.22)
        self._twitch = max(0.0, self._twitch - 0.06)
        for p in self._particles:
            p[0] += p[2] * 0.033
            p[1] += p[3] * 0.033
            p[4] -= 0.05
        self._particles = [p for p in self._particles if p[4] > 0]
        self.update()

    def current_state(self) -> str:
        now = time.monotonic()
        if self._sleeping:
            return "sleep"
        if now < self._work_until:
            return "work"
        if now < self._talk_until:
            return "talk"
        return "idle"

    # ----- show / hide / teleport -------------------------------------------
    def summon(self, spot: QPoint | None = None) -> None:
        self.move(spot or self.default_spot())
        self._sleeping = False
        if self.ghost:
            self._scale, self._rot = 1.0, 0.0
            self.show()
            return
        self._scale, self._rot = 0.0, 0.0
        self.show()
        self.raise_()
        self._frame.start()
        self._burst(26)
        self._anim(0, 1, 420, self._set_scale, QEasingCurve(QEasingCurve.Type.OutBack),
                   done=self.moved_to.emit)

    def dismiss(self, then=None) -> None:
        def finish() -> None:
            self.hide()
            self._frame.stop()
            if then:
                then()
        if self.ghost:
            finish()
            return
        self._anim(self._scale, 0, 260, self._set_scale, QEasingCurve(QEasingCurve.Type.InBack), done=finish)

    def teleport(self) -> None:
        """Portal opens under the cat, it sinks in, reappears at a new spot and peeks out."""
        if self._busy:
            return
        self._busy = True
        out_cubic = QEasingCurve(QEasingCurve.Type.OutCubic)
        in_quad = QEasingCurve(QEasingCurve.Type.InQuad)

        def peek_hold() -> None:
            QTimer.singleShot(260, rise)

        def rise() -> None:
            self._anim(PEEK, 0.0, 320, self._set_sink, QEasingCurve(QEasingCurve.Type.OutBack),
                       done=close_second)

        def close_second() -> None:
            self._anim(1.0, 0.0, 240, self._set_portal, in_quad, done=self._unbusy)

        def open_second() -> None:
            self._anim(0.0, 1.0, 220, self._set_portal, out_cubic, done=peek_up)

        def peek_up() -> None:
            self._anim(1.0, PEEK, 300, self._set_sink, out_cubic, done=peek_hold)

        def land() -> None:
            self.move(self._random_spot())
            self._sink = 1.0
            self.moved_to.emit()
            open_second()

        def close_first() -> None:
            self._anim(1.0, 0.0, 200, self._set_portal, in_quad, done=land)

        def sink_down() -> None:
            self._anim(0.0, 1.0, 380, self._set_sink, QEasingCurve(QEasingCurve.Type.InQuad),
                       done=close_first)

        self._anim(0.0, 1.0, 220, self._set_portal, out_cubic, done=sink_down)

    def _unbusy(self) -> None:
        self._busy = False
        self.moved_to.emit()

    # ----- painting ---------------------------------------------------------
    def _portal_path(self, scale: float) -> tuple[QPointF, float, float]:
        return QPointF(CX, PORTAL_Y), PORTAL_RX * scale, PORTAL_RY * scale

    def _draw_portal_back(self, p: QPainter, now: float) -> None:
        c, rx, ry = self._portal_path(self._portal)
        if rx < 1:
            return
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        glow = QRadialGradient(c, rx * 1.25)
        glow.setColorAt(0.0, QColor(150, 70, 255, 120))
        glow.setColorAt(0.7, QColor(120, 40, 220, 60))
        glow.setColorAt(1.0, QColor(120, 40, 220, 0))
        p.setBrush(glow)
        p.drawEllipse(c, rx * 1.25, ry * 1.5)
        hole = QRadialGradient(c, rx)
        hole.setColorAt(0.0, QColor(10, 2, 24))
        hole.setColorAt(0.75, QColor(46, 12, 96))
        hole.setColorAt(1.0, QColor(110, 40, 200))
        p.setBrush(hole)
        p.drawEllipse(c, rx, ry)
        swirl = QConicalGradient(c, -(now * 140) % 360)
        swirl.setColorAt(0.0, QColor(235, 200, 255))
        swirl.setColorAt(0.25, QColor(160, 70, 255))
        swirl.setColorAt(0.55, QColor(95, 30, 190))
        swirl.setColorAt(0.8, QColor(200, 120, 255))
        swirl.setColorAt(1.0, QColor(235, 200, 255))
        p.setPen(QPen(swirl, 6.0 * max(self._portal, 0.2)))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(c, rx, ry)
        p.setPen(QPen(QColor(255, 255, 255, 90), 1.2))
        p.drawEllipse(c, rx * 0.8, ry * 0.8)
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(14):                       # twinkling sparkles on the rim
            ang = now * 1.3 + i * (math.tau / 14)
            tw = 0.5 + 0.5 * math.sin(now * 7 + i * 1.9)
            p.setBrush(QColor(255, 255, 255, int(70 + 185 * tw)))
            r = 1.0 + 1.6 * tw
            p.drawEllipse(QPointF(c.x() + math.cos(ang) * rx, c.y() + math.sin(ang) * ry), r, r)
        p.restore()

    def _draw_portal_front(self, p: QPainter, now: float) -> None:
        c, rx, ry = self._portal_path(self._portal)
        if rx < 1:
            return
        p.save()
        rim = QPainterPath()
        rim.arcMoveTo(QRectF(c.x() - rx, c.y() - ry, rx * 2, ry * 2), 180)
        rim.arcTo(QRectF(c.x() - rx, c.y() - ry, rx * 2, ry * 2), 180, 180)
        swirl = QConicalGradient(c, -(now * 140) % 360)
        swirl.setColorAt(0.0, QColor(235, 200, 255))
        swirl.setColorAt(0.5, QColor(130, 50, 230))
        swirl.setColorAt(1.0, QColor(235, 200, 255))
        p.setPen(QPen(swirl, 6.0 * max(self._portal, 0.2), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(rim)
        p.restore()

    def paintEvent(self, _event) -> None:
        if self.ghost:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        now = time.monotonic()
        in_portal = self._portal > 0.001 or self._sink > 0.001

        for x, y, _vx, _vy, life in self._particles:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(215, 170, 255, int(220 * max(life, 0))))
            p.drawEllipse(QPointF(x, y), 1.5 + 3 * life, 1.5 + 3 * life)

        if in_portal:
            self._draw_portal_back(p, now)

        p.save()
        if in_portal:
            p.setClipRect(QRectF(0, 0, W, PORTAL_Y))      # nothing draws below the portal's centre line
        p.translate(CX + self._shake, CY + self._sink * SINK_MAX)
        p.rotate(self._rot)
        p.scale(max(self._scale, 0.001), max(self._scale, 0.001))
        draw_cat(p, CAT_SIZE, now - self._t0, self.current_state(),
                 blink=self._blink, talk=0.5 + 0.5 * math.sin(now * 14)
                 if self.current_state() == "talk" else 0.0, twitch=self._twitch)
        p.restore()

        if in_portal:
            self._draw_portal_front(p, now)
            if 0.2 < self._sink < 0.95:               # paws gripping the rim while peeking
                p.setPen(QPen(QColor(34, 36, 48), 1.4))
                p.setBrush(QColor(250, 250, 252))
                for dx in (-26, 26):
                    p.drawEllipse(QPointF(CX + dx, PORTAL_Y + 3), 9, 5.5)

        if self._hold_p > 0:
            p.setBrush(Qt.BrushStyle.NoBrush)
            pen = QPen(QColor(255, 90, 110) if self._hold_p > 0.85 else QColor(255, 255, 255, 220), 5,
                       Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            ring = QRectF(CX - 84, CY - 88, 168, 176)
            p.drawArc(ring, 90 * 16, -int(360 * 16 * self._hold_p))

    # ----- mouse: tap = teleport, hold = shut down ---------------------------
    def _hit(self, pos: QPointF) -> bool:
        dx, dy = (pos.x() - CX) / HIT_RX, (pos.y() - CY) / HIT_RY
        return dx * dx + dy * dy <= 1.0

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.RightButton and self._hit(event.position()):
            self.context_requested.emit(event.globalPosition().toPoint())
            return
        if event.button() != Qt.MouseButton.LeftButton or not self._hit(event.position()) or self._busy:
            return
        self._pressing = True
        self._press_at = time.monotonic()
        self._hold_started_sent = False
        self._hold_fired = False
        self._hold_timer.start()

    def _hold_tick(self) -> None:
        elapsed = (time.monotonic() - self._press_at) * 1000
        if elapsed <= self.tap_ms:
            return
        if not self._hold_started_sent:
            self._hold_started_sent = True
            self.hold_started.emit()
        self._hold_p = min(1.0, (elapsed - self.tap_ms) / max(1, self.hold_ms - self.tap_ms))
        self._shake = math.sin(elapsed / 16.0) * 3.5 * self._hold_p
        if self._hold_p >= 1.0 and not self._hold_fired:
            self._hold_fired = True
            self._hold_timer.stop()
            self._shake = 0.0
            self.held.emit()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or not self._pressing:
            return
        self._pressing = False
        self._hold_timer.stop()
        elapsed = (time.monotonic() - self._press_at) * 1000
        fired = self._hold_fired
        self._hold_p, self._shake = (1.0 if fired else 0.0), 0.0
        if fired:
            return
        if elapsed <= self.tap_ms:
            self.tapped.emit()
            self.teleport()
        else:
            self.hold_cancelled.emit()
        self.update()
