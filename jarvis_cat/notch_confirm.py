"""The Allow panel that slides out from the top edge beside the notch. No cat, and it never takes focus."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

WIDTH = 320
OFFSET = 170          # pixels right of screen centre, where the closed notch ends

STYLE = """
#panel { background: #000; border: 1px solid #222; border-top: none;
         border-bottom-left-radius: 22px; border-bottom-right-radius: 22px; }
QLabel { color: #f2f2f2; font: 13px 'Segoe UI'; }
QPushButton { color: #fff; background: #2a2a2c; border: none; border-radius: 13px;
              padding: 6px 18px; font: 600 13px 'Segoe UI'; }
QPushButton#allow { background: #0a84ff; }
"""


class NotchConfirm(QWidget):
    def __init__(self) -> None:
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedWidth(WIDTH)
        self._answer: Callable[[bool], None] | None = None

        panel = QFrame(self, objectName="panel")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(panel)
        box = QVBoxLayout(panel)
        box.setContentsMargins(16, 12, 16, 12)
        self.label = QLabel(wordWrap=True)
        self.label.setTextFormat(Qt.PlainText)        # the question comes from the model
        box.addWidget(self.label)
        row = QHBoxLayout()
        row.addStretch()
        for text, name, ok in (("Cancel", "cancel", False), ("Allow", "allow", True)):
            button = QPushButton(text, objectName=name)
            button.setFocusPolicy(Qt.NoFocus)
            button.clicked.connect(lambda _=False, v=ok: self._pick(v))
            row.addWidget(button)
        box.addLayout(row)
        self.setStyleSheet(STYLE)

        self.slide = QPropertyAnimation(self, b"pos", self)
        self.slide.setDuration(260)
        self.slide.setEasingCurve(QEasingCurve.OutBack)

    def ask(self, question: str, answer: Callable[[bool], None]) -> None:
        self.dismiss()                                # an older question is answered "no"
        self._answer = answer
        self.label.setText(question if len(question) <= 220 else question[:217] + "...")
        self.adjustSize()
        screen = QGuiApplication.primaryScreen().geometry()
        x = min(screen.center().x() + OFFSET, screen.right() - WIDTH)
        start, end = QPoint(x, screen.top() - self.height()), QPoint(x, screen.top())
        self.move(start)
        self.show()
        self.slide.setStartValue(start)
        self.slide.setEndValue(end)
        self.slide.start()

    def dismiss(self) -> None:
        if self._answer:
            self._pick(False)

    def _pick(self, ok: bool) -> None:
        answer, self._answer = self._answer, None
        self.slide.stop()
        self.hide()                                   # gone before Skydive carries on
        if answer:
            answer(ok)
