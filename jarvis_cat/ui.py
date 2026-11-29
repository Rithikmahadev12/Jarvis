"""Floating panels: speech bubble, card, command bar. All frameless, always on top."""

from __future__ import annotations

from typing import Callable, Iterable, Optional

from PySide6.QtCore import QPointF, QRect, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QTextBrowser, QVBoxLayout, QWidget)

TAIL = 11
BASE = 14

QSS = """
QLabel#title { color: #9aa0ae; font-size: 10px; font-weight: 700; letter-spacing: 1px; }
QLabel#bubble { color: #e8f6ff; font-size: 13px; }
QTextBrowser { background: transparent; border: none; color: #e8f6ff; font-size: 13px; }
QLineEdit { background: rgba(255,255,255,14); border: 1px solid rgba(255,255,255,26);
            border-radius: 10px; padding: 8px 12px; color: #f2fbff; font-size: 14px;
            selection-background-color: #4a5068; }
QLineEdit:focus { border: 1px solid rgba(255,255,255,70); }
QPushButton { background: rgba(255,255,255,16); color: #dff6ff; border: 1px solid rgba(255,255,255,30);
              border-radius: 9px; padding: 6px 12px; font-size: 12px; }
QPushButton:hover { background: rgba(255,255,255,30); border-color: rgba(255,255,255,60); }
QPushButton#primary { background: #ececf2; color: #14141a; border: none; font-weight: 700; }
QPushButton#primary:hover { background: #ffffff; }
QPushButton#danger { color: #ff9aa8; }
QPushButton#danger:hover { background: rgba(255,90,110,45); border-color: rgba(255,90,110,140); }
QPushButton#mic:pressed { background: #ff4d6a; color: white; }
"""


class GlassPanel(QWidget):
    """Rounded dark-glass window with an optional speech-bubble tail."""

    def __init__(self, takes_focus: bool = False) -> None:
        flags = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                 | Qt.WindowType.Tool | Qt.WindowType.NoDropShadowWindowHint)
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, not takes_focus)
        self.setStyleSheet(QSS)
        self._tail_side = "down"        # tail sits on this side of the panel
        self._tail_x = 40.0
        self._root = QVBoxLayout(self)
        self._root.setSpacing(8)
        self._apply_margins()

    def _apply_margins(self) -> None:
        top = BASE + (TAIL if self._tail_side == "up" else 0)
        bottom = BASE + (TAIL if self._tail_side == "down" else 0)
        self._root.setContentsMargins(BASE, top, BASE, bottom)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        body = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        if self._tail_side == "down":
            body.setBottom(body.bottom() - TAIL)
        else:
            body.setTop(body.top() + TAIL)
        path = QPainterPath()
        path.addRoundedRect(body, 16, 16)
        tx = min(max(self._tail_x, 26), self.width() - 26)
        tail = QPainterPath()
        if self._tail_side == "down":
            tail.moveTo(tx - 9, body.bottom())
            tail.lineTo(tx, body.bottom() + TAIL - 1)
            tail.lineTo(tx + 9, body.bottom())
        else:
            tail.moveTo(tx - 9, body.top())
            tail.lineTo(tx, body.top() - TAIL + 1)
            tail.lineTo(tx + 9, body.top())
        tail.closeSubpath()
        path = path.united(tail)
        p.setPen(QPen(QColor(255, 255, 255, 28), 1.0))
        p.setBrush(QColor(22, 23, 30, 244))
        p.drawPath(path)

    def place_near(self, anchor: QRect, prefer: str = "above") -> str:
        """Put the panel next to anchor (global coords). Returns the side used."""
        screen = QGuiApplication.screenAt(anchor.center()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        self.adjustSize()
        w, h = self.width(), self.height()
        gap = 2
        above_y = anchor.top() - h - gap
        below_y = anchor.bottom() + gap
        side = prefer
        if prefer == "above" and above_y < area.top():
            side = "below"
        elif prefer == "below" and below_y + h > area.bottom():
            side = "above"
        want = "down" if side == "above" else "up"
        if want != self._tail_side:
            self._tail_side = want
            self._apply_margins()
            self.adjustSize()
            w, h = self.width(), self.height()
        x = min(max(anchor.center().x() - w // 2, area.left() + 6), area.right() - w - 6)
        y = anchor.top() - h - gap if side == "above" else anchor.bottom() + gap
        y = min(max(y, area.top() + 4), area.bottom() - h - 4)
        self._tail_x = anchor.center().x() - x
        self.move(int(x), int(y))
        self.update()
        return side


class Bubble(GlassPanel):
    """Short-lived speech bubble. Never takes clicks."""

    def __init__(self) -> None:
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.label = QLabel()
        self.label.setObjectName("bubble")
        self.label.setWordWrap(True)
        self.label.setMaximumWidth(280)
        self._root.addWidget(self.label)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def say(self, text: str, ttl_ms: int = 3200) -> None:
        self.label.setText(text)
        self.adjustSize()
        self.show()
        self.raise_()
        self._timer.start(ttl_ms)


class Card(GlassPanel):
    """Title, scrollable body and a row of buttons."""

    def __init__(self) -> None:
        super().__init__()
        self.title = QLabel()
        self.title.setObjectName("title")
        self.body = QTextBrowser()
        self.body.setOpenExternalLinks(True)
        self.body.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.body.setFixedWidth(380)
        self.row = QHBoxLayout()
        self.row.setSpacing(6)
        self._root.addWidget(self.title)
        self._root.addWidget(self.body)
        self._root.addLayout(self.row)
        self.key: Optional[str] = None

    def configure(self, title: str, body: str, buttons: Iterable[tuple], mono: bool = False,
                  key: Optional[str] = None) -> None:
        """buttons: (label, callback, style) where style is '', 'primary' or 'danger'."""
        self.key = key
        self.title.setText(title.upper())
        font = QFont("Consolas" if mono else self.font().family(), 11 if mono else 10)
        self.body.setFont(font)
        self.body.setPlainText(body)
        doc = self.body.document()
        doc.setTextWidth(366)
        self.body.setFixedHeight(int(min(max(doc.size().height() + 8, 34), 230)))
        while self.row.count():
            item = self.row.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.row.addStretch(1)
        for label, callback, style in buttons:
            btn = QPushButton(label)
            if style:
                btn.setObjectName(style)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, cb=callback: cb())
            self.row.addWidget(btn)
        self.adjustSize()


class CommandBar(GlassPanel):
    submitted = Signal(str)
    mic_down = Signal()
    mic_up = Signal()
    closed = Signal()

    CHIPS = (("Finish this for me", "finish"), ("Draft a reply", "reply"), ("What's next?", "next"))

    def __init__(self, title: str = "Sir") -> None:
        super().__init__(takes_focus=True)
        self.input = QLineEdit()
        self.input.setPlaceholderText(f"Hand it off, {title}.")
        self.input.setMinimumWidth(380)
        self.input.returnPressed.connect(self._send)
        send = QPushButton("Hand off")
        send.setObjectName("primary")
        send.clicked.connect(self._send)
        self.mic = QPushButton("Hold to talk")
        self.mic.setObjectName("mic")
        self.mic.pressed.connect(self.mic_down.emit)
        self.mic.released.connect(self.mic_up.emit)
        top = QHBoxLayout()
        top.addWidget(self.input, 1)
        top.addWidget(self.mic)
        top.addWidget(send)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        for label, key in self.CHIPS:
            b = QPushButton(label)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self.submitted.emit(f"@{k}"))
            chips.addWidget(b)
        chips.addStretch(1)
        self._root.addLayout(top)
        self._root.addLayout(chips)

    def _send(self) -> None:
        text = self.input.text().strip()
        if text:
            self.input.clear()
            self.submitted.emit(text)

    def activate(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()
        self.input.setFocus()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            self.closed.emit()
            return
        super().keyPressEvent(event)
