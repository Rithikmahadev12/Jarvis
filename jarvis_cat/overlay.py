"""The windows. One generic OverlayWidget draws any spec from widgetspec.py; OverlayManager owns them all.

Every widget is frameless, always on top, draggable, resizable from any edge or corner, and has an X.
Clicking one never takes keyboard focus from the game (WindowDoesNotAcceptFocus), and counters and
timers can be driven from the keyboard with global hotkeys while the game is in the foreground.

Everything is painted by hand so the text scales with the window: drag a counter bigger and the number grows.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QPoint, QRect, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QCursor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QWidget

from . import config, widgetspec as W
from .capture import exclude_from_capture
from .hotkeys import Hotkeys

HEADER = 28
EDGE = 7
MIN_W, MIN_H = 132, 92
DEFAULT_SIZE = {"counter": (230, 150), "timer": (230, 130), "stopwatch": (230, 130),
                "checklist": (260, 190), "note": (260, 140), "coach": (340, 170)}
FLASH_TICKS = 30


def _fl(*flags) -> int:
    """OR Qt flags of different enum classes into one int (PySide6 will not mix them itself)."""
    out = 0
    for f in flags:
        out |= int(getattr(f, "value", f))
    return out


AL_C = _fl(Qt.AlignmentFlag.AlignCenter)
AL_L = _fl(Qt.AlignmentFlag.AlignLeft, Qt.AlignmentFlag.AlignVCenter)
AL_R = _fl(Qt.AlignmentFlag.AlignRight, Qt.AlignmentFlag.AlignVCenter)
AL_WRAP = _fl(Qt.AlignmentFlag.AlignLeft, Qt.AlignmentFlag.AlignTop, Qt.TextFlag.TextWordWrap)
AL_WRAP_C = _fl(Qt.AlignmentFlag.AlignHCenter, Qt.AlignmentFlag.AlignVCenter, Qt.TextFlag.TextWordWrap)


def _font(px: int, bold: bool = False) -> QFont:
    f = QFont()
    f.setPixelSize(max(8, int(px)))
    f.setBold(bold)
    return f


class OverlayWidget(QWidget):
    closed = Signal(str)          # wid
    changed = Signal()            # value, size or place changed: worth saving
    finished = Signal(str)        # a timer ran out or a counter hit its goal
    action = Signal(str, str)     # (wid, name) for buttons the manager handles itself (coach)

    def __init__(self, wid: str, spec: dict) -> None:
        flags = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                 | Qt.WindowType.Tool | Qt.WindowType.NoDropShadowWindowHint
                 | Qt.WindowType.WindowDoesNotAcceptFocus)
        super().__init__(None, flags)
        self.wid, self.spec = wid, dict(spec)
        self.kind = self.spec["kind"]
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setMinimumSize(MIN_W, MIN_H)
        w, h = DEFAULT_SIZE.get(self.kind, (230, 140))
        geom = self.spec.get("geom")
        if geom and len(geom) == 4:
            self.setGeometry(*geom)
        else:
            self.resize(w, h)
        self.accent = QColor(self.spec.get("color") or W.PALETTE[0])
        # counters
        self.value = int(self.spec.get("value", 0))
        # timers and stopwatches
        self.total = float(self.spec.get("seconds", 0) or 0)
        self.remaining = self.total
        self.elapsed = 0.0
        self.running = False
        self.done = False
        self.flash = 0
        self._edge_t = 0.0
        # checklists
        self.done_items = set(self.spec.get("done") or [])
        # coach
        self.text = str(self.spec.get("text") or "")
        self.paused = False
        # mouse state
        self._mode: Optional[str] = None
        self._press_pos = QPoint()
        self._press_geom = QRect()
        self._press_edges = (False, False, False, False)
        self._press_action: Optional[str] = None
        self._moved = False
        self._hover_close = False
        self._hover_action: Optional[str] = None
        self._clock = QTimer(self)
        self._clock.setInterval(100)
        self._clock.timeout.connect(self._on_clock)

    # ---------------------------------------------------------------- state
    def to_spec(self) -> dict:
        out = dict(self.spec)
        g = self.geometry()
        out["geom"] = [g.x(), g.y(), g.width(), g.height()]
        if self.kind == "counter":
            out["value"] = self.value
        elif self.kind == "checklist":
            out["done"] = sorted(self.done_items)
        return out

    def bump(self, delta: int) -> None:
        if self.kind != "counter":
            return
        before = self.value
        self.value += delta * int(self.spec.get("step", 1))
        goal = self.spec.get("goal")
        if goal and before < goal <= self.value:
            self.flash = FLASH_TICKS
            self._clock.start()
            self.finished.emit(self.wid)
        self.update()
        self.changed.emit()

    def reset(self) -> None:
        self.value = 0 if self.kind == "counter" else self.value
        self.remaining, self.elapsed, self.done, self.running, self.flash = self.total, 0.0, False, False, 0
        self.done_items.clear()
        self._clock.stop()
        self.update()
        self.changed.emit()

    def toggle_run(self) -> None:
        if self.kind not in ("timer", "stopwatch"):
            return
        if self.running:
            self.running = False
            self._clock.stop()
        else:
            if self.kind == "timer" and self.remaining <= 0:
                self.remaining, self.done = self.total, False
            self.running = True
            now = time.monotonic()
            self._edge_t = now + self.remaining if self.kind == "timer" else now - self.elapsed
            self._clock.start()
        self.update()

    def set_text(self, text: str) -> None:
        self.text = text
        self.update()

    def _on_clock(self) -> None:
        now = time.monotonic()
        if self.running:
            if self.kind == "timer":
                self.remaining = max(0.0, self._edge_t - now)
                if self.remaining <= 0:
                    self.running, self.done, self.flash = False, True, FLASH_TICKS
                    QApplication.beep()
                    self.finished.emit(self.wid)
            else:
                self.elapsed = now - self._edge_t
        if self.flash:
            self.flash -= 1
        if not self.running and not self.flash:
            self._clock.stop()
        self.update()

    # ---------------------------------------------------------------- geometry of the pieces
    def _close_rect(self) -> QRect:
        return QRect(self.width() - 27, 5, 20, 20)

    def _footer_h(self) -> int:
        if self.kind in ("counter", "timer", "stopwatch", "coach"):
            return max(30, min(46, int(self.height() * 0.22)))
        return 0

    def _body(self) -> QRect:
        return QRect(10, HEADER, self.width() - 20, self.height() - HEADER - self._footer_h() - 6)

    def _buttons(self) -> list:
        fh = self._footer_h()
        if not fh:
            return []
        labels = {"counter": [("\u2212", "dec"), ("reset", "reset"), ("+", "inc")],
                  "timer": [("Pause" if self.running else "Start", "toggle"), ("reset", "reset")],
                  "stopwatch": [("Pause" if self.running else "Start", "toggle"), ("reset", "reset")],
                  "coach": [("Resume" if self.paused else "Pause", "pause"), ("Ask", "ask")]}[self.kind]
        total_w = self.width() - 20
        gap = 6
        widths = [0.3, 0.25, 0.45] if self.kind == "counter" else [1 / len(labels)] * len(labels)
        x, rects = 10, []
        for (label, name), frac in zip(labels, widths):
            w = int((total_w - gap * (len(labels) - 1)) * frac)
            rects.append((label, QRect(x, self.height() - fh - 4, w, fh - 4 + 2), name))
            x += w + gap
        return rects

    def _row_rects(self) -> list:
        items = self.spec.get("items") or []
        if not items:
            return []
        body = self._body()
        row_h = max(22, min(44, body.height() // len(items)))
        return [QRect(body.x(), body.y() + i * row_h, body.width(), row_h) for i in range(len(items))]

    # ---------------------------------------------------------------- painting
    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        flashing = self.flash and (self.flash // 3) % 2 == 0
        path = QPainterPath()
        path.addRoundedRect(QRectF(1, 1, w - 2, h - 2), 14, 14)
        p.setPen(QPen(QColor(self.accent.red(), self.accent.green(), self.accent.blue(), 200 if flashing else 110), 1.4))
        p.setBrush(QColor(60, 70, 60, 245) if flashing else QColor(22, 23, 30, 238))
        p.drawPath(path)

        title = str(self.spec.get("title") or self.kind).upper()
        if self.kind == "checklist":
            n = len(self.spec.get("items") or [])
            title += f"  {len(self.done_items)}/{n}"
        tx = 12
        if self.kind == "coach":
            live = QColor(255, 77, 106) if not self.paused else QColor(120, 124, 140)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(live)
            p.drawEllipse(QPoint(18, HEADER // 2), 4, 4)
            tx = 30
        p.setPen(QColor(154, 160, 174))
        p.setFont(_font(11, True))
        p.drawText(QRect(tx, 0, w - tx - 34, HEADER), AL_L, p.fontMetrics().elidedText(
            title, Qt.TextElideMode.ElideRight, w - tx - 34))

        cr = self._close_rect()
        p.setPen(QPen(QColor(255, 154, 168) if self._hover_close else QColor(154, 160, 174), 1.8))
        p.drawLine(cr.left() + 5, cr.top() + 5, cr.right() - 5, cr.bottom() - 5)
        p.drawLine(cr.right() - 5, cr.top() + 5, cr.left() + 5, cr.bottom() - 5)

        {"counter": self._paint_counter, "timer": self._paint_clock, "stopwatch": self._paint_clock,
         "checklist": self._paint_checklist, "note": self._paint_text, "coach": self._paint_text}[self.kind](p)

        for label, rect, name in self._buttons():
            hot = name == self._hover_action
            p.setPen(QPen(QColor(255, 255, 255, 70 if hot else 34), 1))
            p.setBrush(QColor(255, 255, 255, 40 if hot else 16))
            p.drawRoundedRect(QRectF(rect), 9, 9)
            p.setPen(QColor(223, 246, 255))
            p.setFont(_font(min(22, rect.height() * 0.5), name in ("inc", "dec")))
            p.drawText(rect, AL_C, label)
        # resize grip hint
        p.setPen(QPen(QColor(255, 255, 255, 60), 1.2))
        for d in (5, 9, 13):
            p.drawLine(w - d - 2, h - 5, w - 5, h - d - 2)

    def _paint_counter(self, p: QPainter) -> None:
        body = self._body()
        txt = str(self.value)
        px = max(16, int(min(body.height() * 0.78, body.width() / max(1, len(txt)) * 1.25)))
        p.setPen(self.accent)
        p.setFont(_font(px, True))
        p.drawText(body, AL_C, txt)
        goal = self.spec.get("goal")
        if goal:
            p.setPen(QColor(154, 160, 174))
            p.setFont(_font(12))
            p.drawText(body.adjusted(0, 0, -4, 0), AL_R, f"/ {goal}")
            frac = max(0.0, min(1.0, self.value / goal))
            bar = QRectF(body.x(), body.bottom() - 4, body.width(), 4)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 28))
            p.drawRoundedRect(bar, 2, 2)
            p.setBrush(self.accent)
            p.drawRoundedRect(QRectF(bar.x(), bar.y(), bar.width() * frac, bar.height()), 2, 2)

    def _paint_clock(self, p: QPainter) -> None:
        body = self._body()
        if self.kind == "timer":
            txt = "DONE" if self.done else W.fmt_time(self.remaining)
            urgent = self.running and self.remaining <= 10
        else:
            txt = W.fmt_time(self.elapsed, tenths=True)
            urgent = False
        px = max(16, int(min(body.height() * 0.62, body.width() / max(1, len(txt)) * 1.5)))
        p.setPen(QColor(255, 120, 120) if urgent else self.accent)
        p.setFont(_font(px, True))
        p.drawText(body, AL_C, txt)

    def _paint_checklist(self, p: QPainter) -> None:
        items = self.spec.get("items") or []
        for i, (rect, item) in enumerate(zip(self._row_rects(), items)):
            checked = i in self.done_items
            box = min(rect.height() - 8, 22)
            bx = QRectF(rect.x() + 2, rect.y() + (rect.height() - box) / 2, box, box)
            p.setPen(QPen(self.accent, 1.6))
            p.setBrush(self.accent if checked else Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(bx, 5, 5)
            if checked:
                p.setPen(QPen(QColor(22, 23, 30), 2.2))
                p.drawLine(int(bx.x() + box * 0.25), int(bx.y() + box * 0.55), int(bx.x() + box * 0.43), int(bx.y() + box * 0.75))
                p.drawLine(int(bx.x() + box * 0.43), int(bx.y() + box * 0.75), int(bx.x() + box * 0.78), int(bx.y() + box * 0.28))
            p.setPen(QColor(120, 124, 140) if checked else QColor(232, 246, 255))
            f = _font(max(11, rect.height() * 0.45))
            f.setStrikeOut(checked)
            p.setFont(f)
            tr = QRect(int(bx.right()) + 10, rect.y(), rect.width() - box - 14, rect.height())
            p.drawText(tr, AL_L, p.fontMetrics().elidedText(item, Qt.TextElideMode.ElideRight, tr.width()))

    def _paint_text(self, p: QPainter) -> None:
        body = self._body()
        text = self.text or ("Waiting for the next callout." if self.kind == "coach" else "")
        size = 30
        while size > 11:
            p.setFont(_font(size))
            need = p.fontMetrics().boundingRect(QRect(0, 0, body.width(), 10000), AL_WRAP, text).height()
            if need <= body.height():
                break
            size -= 2
        p.setFont(_font(size))
        p.setPen(QColor(232, 246, 255) if self.text else QColor(120, 124, 140))
        p.drawText(body, AL_WRAP, text)

    # ---------------------------------------------------------------- mouse
    def _edges_at(self, pos: QPoint) -> tuple:
        return (pos.x() <= EDGE, pos.y() <= EDGE, pos.x() >= self.width() - EDGE, pos.y() >= self.height() - EDGE)

    def _cursor_for(self, e: tuple) -> Qt.CursorShape:
        left, top, right, bottom = e
        if (left and top) or (right and bottom):
            return Qt.CursorShape.SizeFDiagCursor
        if (right and top) or (left and bottom):
            return Qt.CursorShape.SizeBDiagCursor
        if left or right:
            return Qt.CursorShape.SizeHorCursor
        if top or bottom:
            return Qt.CursorShape.SizeVerCursor
        return Qt.CursorShape.ArrowCursor

    def _action_at(self, pos: QPoint) -> Optional[str]:
        for _label, rect, name in self._buttons():
            if rect.contains(pos):
                return name
        return None

    def mousePressEvent(self, ev) -> None:
        if ev.button() != Qt.MouseButton.LeftButton:
            return
        pos = ev.position().toPoint()
        self._press_pos, self._press_geom, self._moved = ev.globalPosition().toPoint(), self.geometry(), False
        edges = self._edges_at(pos)
        if self._close_rect().contains(pos):
            self._mode = "close"
        elif any(edges):
            self._mode, self._press_edges = "resize", edges
        else:
            act = self._action_at(pos)
            if act:
                self._mode, self._press_action = "button", act
            else:
                self._mode = "drag"

    def mouseMoveEvent(self, ev) -> None:
        pos = ev.position().toPoint()
        gpos = ev.globalPosition().toPoint()
        if self._mode == "resize":
            self._moved = True
            dx, dy = gpos.x() - self._press_pos.x(), gpos.y() - self._press_pos.y()
            g = QRect(self._press_geom)
            left, top, right, bottom = self._press_edges
            if left:
                g.setLeft(min(g.left() + dx, g.right() - MIN_W + 1))
            if right:
                g.setRight(max(g.right() + dx, g.left() + MIN_W - 1))
            if top:
                g.setTop(min(g.top() + dy, g.bottom() - MIN_H + 1))
            if bottom:
                g.setBottom(max(g.bottom() + dy, g.top() + MIN_H - 1))
            self.setGeometry(g)
            return
        if self._mode == "drag":
            d = gpos - self._press_pos
            if self._moved or abs(d.x()) + abs(d.y()) > 4:
                self._moved = True
                self.move(self._press_geom.topLeft() + d)
            return
        hover_close = self._close_rect().contains(pos)
        hover_action = self._action_at(pos)
        if hover_close != self._hover_close or hover_action != self._hover_action:
            self._hover_close, self._hover_action = hover_close, hover_action
            self.update()
        self.setCursor(self._cursor_for(self._edges_at(pos)))

    def mouseReleaseEvent(self, ev) -> None:
        if ev.button() != Qt.MouseButton.LeftButton:
            return
        pos = ev.position().toPoint()
        mode, self._mode = self._mode, None
        if mode == "close" and self._close_rect().contains(pos):
            self.closed.emit(self.wid)
        elif mode == "button" and self._action_at(pos) == self._press_action:
            self._do_action(self._press_action)
        elif mode == "drag" and not self._moved:
            self._body_click(pos)
        elif mode in ("drag", "resize") and self._moved:
            self.changed.emit()

    def _do_action(self, name: Optional[str]) -> None:
        if name == "inc":
            self.bump(1)
        elif name == "dec":
            self.bump(-1)
        elif name == "reset":
            self.reset()
        elif name == "toggle":
            self.toggle_run()
        elif name in ("pause", "ask"):
            if name == "pause":
                self.paused = not self.paused
                self.update()
            self.action.emit(self.wid, name)

    def _body_click(self, pos: QPoint) -> None:
        if self.kind == "counter" and self._body().contains(pos):
            self.bump(1)                                  # tap the number to count
        elif self.kind == "checklist":
            for i, rect in enumerate(self._row_rects()):
                if rect.contains(pos):
                    self.done_items ^= {i}
                    self.update()
                    self.changed.emit()
                    return
        elif self.kind in ("timer", "stopwatch") and self._body().contains(pos):
            self.toggle_run()

    def wheelEvent(self, ev) -> None:
        if self.kind == "counter":
            self.bump(1 if ev.angleDelta().y() > 0 else -1)

    def leaveEvent(self, _ev) -> None:
        self._hover_close, self._hover_action = False, None
        self.update()

    def resizeEvent(self, _ev) -> None:
        self.update()


class OverlayManager(QObject):
    """Owns every overlay. The controller talks to this and never to a window directly."""

    say = Signal(str)             # a sentence the cat should say
    hotkey = Signal(str)          # from the hotkey thread, queued onto the UI thread
    coach_action = Signal(str)    # 'pause' or 'ask' pressed on the coach window
    coach_closed = Signal()

    def __init__(self, cfg: Optional[dict] = None, path: Optional[Path] = None, use_hotkeys: bool = True) -> None:
        super().__init__()
        self.cfg = cfg or {}
        self.path = path or (config.LOG_DIR / "widgets.json")
        self.widgets: dict[str, OverlayWidget] = {}
        self.last_wid = ""
        self.use_hotkeys = use_hotkeys
        self._hk: Optional[Hotkeys] = None
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(500)
        self._save_timer.timeout.connect(self.save)
        self.hotkey.connect(self._on_hotkey)

    # ---------------------------------------------------------------- hotkeys
    def _taken(self) -> set:
        return {w.spec.get("hotkey") for w in self.widgets.values() if w.spec.get("hotkey")}

    def _hotkeys(self) -> Optional[Hotkeys]:
        if not self.use_hotkeys:
            return None
        if self._hk is None:
            self._hk = Hotkeys(lambda tag: self.hotkey.emit(tag),
                               lambda combo, why: self.say.emit(f"{combo} didn't work, {why}"))
            self._hk.start()
        return self._hk

    def _bind(self, w: OverlayWidget) -> None:
        hk = w.spec.get("hotkey")
        reg = self._hotkeys()
        if not hk or reg is None:
            return
        if w.kind == "counter":
            reg.register(hk, f"{w.wid}:inc")
            down = W.with_shift(hk)
            if down:
                reg.register(down, f"{w.wid}:dec")
        elif w.kind in ("timer", "stopwatch"):
            reg.register(hk, f"{w.wid}:toggle")

    def _unbind(self, w: OverlayWidget) -> None:
        hk = w.spec.get("hotkey")
        if not hk or self._hk is None:
            return
        self._hk.unregister(hk)
        down = W.with_shift(hk)
        if down:
            self._hk.unregister(down)

    def _on_hotkey(self, tag: str) -> None:
        wid, _, act = tag.partition(":")
        w = self.widgets.get(wid)
        if not w:
            return
        self.last_wid = wid
        {"inc": lambda: w.bump(1), "dec": lambda: w.bump(-1), "toggle": w.toggle_run}.get(act, lambda: None)()

    # ---------------------------------------------------------------- lifecycle
    def count(self) -> int:
        return len([w for w in self.widgets.values() if w.kind != "coach"])

    def _slot_for(self, w: OverlayWidget) -> None:
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        gap, x = 12, area.right() - w.width() - 24
        while x >= area.left():
            y = area.top() + 90
            while y + w.height() <= area.bottom() - 10:
                trial = QRect(x, y, w.width(), w.height())
                if not any(trial.intersects(o.geometry()) for o in self.widgets.values() if o.isVisible()):
                    w.move(x, y)
                    return
                y += w.height() // 2 + gap
            x -= w.width() + gap
        w.move(area.right() - w.width() - 24, area.top() + 90)

    def spawn(self, spec: dict, announce: bool = True) -> Optional[str]:
        clean = W.normalize(spec)
        if not clean:
            return None
        if clean["kind"] in ("counter", "timer", "stopwatch") and not clean.get("hotkey"):
            clean["hotkey"] = W.default_hotkey(self._taken())
        wid = uuid.uuid4().hex[:8]
        w = OverlayWidget(wid, clean)
        w.closed.connect(self.close)
        w.changed.connect(self._save_timer.start)
        w.finished.connect(self._on_finished)
        if "geom" not in clean:
            self._slot_for(w)
        self.widgets[wid] = w
        self.last_wid = wid
        w.show()
        w.raise_()
        self._hide_from_capture(w)
        self._bind(w)
        self._save_timer.start()
        if announce:
            self.say.emit(self._intro(w))
        return wid

    def _intro(self, w: OverlayWidget) -> str:
        hk = w.spec.get("hotkey")
        pretty = hk.upper().replace("+", " + ") if hk else ""
        if w.kind == "counter":
            tail = f" Press {pretty} to add one, add Shift to take one off. Tap it, or say plus one." if hk else ""
            return f"{w.spec['title']} counter is up.{tail}"
        if w.kind in ("timer", "stopwatch"):
            return f"{w.spec['title']} is up. Tap it or press {pretty} to start." if hk else f"{w.spec['title']} is up."
        return f"{w.spec['title']} is up."

    def _on_finished(self, wid: str) -> None:
        w = self.widgets.get(wid)
        if not w:
            return
        if w.kind == "timer":
            self.say.emit(f"{w.spec['title']} is done.")
        elif w.kind == "counter":
            self.say.emit(f"Goal reached, {w.value} {w.spec['title'].lower()}.")

    def close(self, wid: str) -> None:
        w = self.widgets.pop(wid, None)
        if not w:
            return
        was_coach = w.kind == "coach"
        self._unbind(w)
        w.hide()
        w.deleteLater()
        if self.last_wid == wid:
            self.last_wid = next(reversed(self.widgets), "") if self.widgets else ""
        self.save()
        if was_coach:
            self.coach_closed.emit()

    def close_all(self, include_coach: bool = False) -> int:
        ids = [i for i, w in self.widgets.items() if include_coach or w.kind != "coach"]
        for i in ids:
            self.close(i)
        return len(ids)

    def shutdown(self) -> None:
        self.save()
        if self._hk:
            self._hk.stop()
        for w in list(self.widgets.values()):
            w.hide()

    # ---------------------------------------------------------------- finding and driving widgets
    def find(self, hint: str = "", kinds: Optional[tuple] = None) -> list:
        pool = [w for w in self.widgets.values() if w.kind != "coach" and (not kinds or w.kind in kinds)]
        hits = [w for w in pool if W.match_hint(w.spec.get("title", ""), hint)]
        if hint or len(hits) <= 1:
            return hits
        last = self.widgets.get(self.last_wid)
        return [last] if last in hits else hits[-1:]

    def bump(self, hint: str, delta: int) -> tuple:
        hits = self.find(hint, ("counter",))
        if not hits:
            return False, "I don't have a counter up for that"
        for w in hits:
            self.last_wid = w.wid
            w.bump(delta)
        w = hits[0]
        return True, f"{w.value} {w.spec['title'].lower()}"

    def reset(self, hint: str) -> tuple:
        hits = self.find(hint)
        for w in hits:
            w.reset()
        return (True, "Reset") if hits else (False, "Nothing like that is up")

    def close_matching(self, hint: str) -> int:
        hits = self.find(hint)
        for w in hits:
            self.close(w.wid)
        return len(hits)

    # ---------------------------------------------------------------- coach window
    def coach_window(self) -> Optional[OverlayWidget]:
        return next((w for w in self.widgets.values() if w.kind == "coach"), None)

    def open_coach(self, game: str) -> None:
        if self.coach_window():
            self.coach_window().set_text("")
            return
        spec = {"kind": "coach", "title": f"Coach \u00b7 {game}" if game else "Coach", "text": "",
                "color": "#fca5a5"}
        wid = uuid.uuid4().hex[:8]
        w = OverlayWidget(wid, spec)
        w.closed.connect(self.close)
        w.action.connect(lambda _wid, name: self.coach_action.emit(name))
        self._slot_for(w)
        self.widgets[wid] = w
        w.show()
        w.raise_()
        self._hide_from_capture(w)

    def _hide_from_capture(self, w: "OverlayWidget") -> None:
        if (self.cfg or {}).get("hide_from_capture", True):
            exclude_from_capture(int(w.winId()))

    def coach_text(self, text: str) -> None:
        w = self.coach_window()
        if w:
            w.set_text(text)

    def coach_paused(self) -> bool:
        w = self.coach_window()
        return bool(w and w.paused)

    # ---------------------------------------------------------------- persistence
    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps([w.to_spec() for w in self.widgets.values() if w.kind != "coach"]),
                           encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass

    def restore(self) -> int:
        try:
            specs = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return 0
        n = 0
        for spec in specs if isinstance(specs, list) else []:
            if self.spawn(spec, announce=False):
                n += 1
        return n
