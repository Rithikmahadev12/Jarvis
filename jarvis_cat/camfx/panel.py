"""The effects palette: a small always-on-top strip with the live preview on it.

It is shown while the effects mode is on, and it is the one place to look: the
preview, the remaining snaps, the effect list, and go-live / discard while an
effect is being tried out. The notch shows the same state in words; the panel is
where you watch yourself and click.

Qt only, no logic of its own: it emits what was clicked and the controller does it.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QSizePolicy, QVBoxLayout, QWidget)


class Palette(QWidget):
    picked = Signal(str)          # an effect was chosen for preview
    go_live = Signal()
    discard = Signal()
    stop = Signal()
    shot = Signal()               # take the empty-room plate again

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFixedWidth(360)
        self.setStyleSheet("""
            QWidget { background: #14141a; color: #f2f2f5; font-family: 'Segoe UI'; font-size: 9pt; }
            QPushButton { background: #23232c; border: 1px solid #33333f; border-radius: 8px; padding: 5px 8px; }
            QPushButton:hover { background: #2c2c38; }
            QPushButton#on { background: #2f4f8f; border-color: #5b8cff; }
            QPushButton#go { background: #2f7f4f; }
            QPushButton#bad { background: #6f2f2f; }
            QLabel#head { font-weight: 600; font-size: 10pt; }
            QLabel#meta { color: #9a9aa6; }
        """)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 10)
        root.setSpacing(7)

        head = QHBoxLayout()
        self.title = QLabel("Camera effects")
        self.title.setObjectName("head")
        head.addWidget(self.title)
        head.addStretch(1)
        stop = QPushButton("stop")
        stop.setObjectName("bad")
        stop.clicked.connect(self.stop.emit)
        head.addWidget(stop)
        root.addLayout(head)

        self.preview = QLabel()
        self.preview.setFixedSize(340, 191)
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setStyleSheet("background: #0a0a0d; border-radius: 8px;")
        self.preview.setText("no camera yet")
        root.addWidget(self.preview)

        self.meta = QLabel("step back so the room is empty — taking the photo")
        self.meta.setObjectName("meta")
        self.meta.setWordWrap(True)
        root.addWidget(self.meta)

        self.list_box = QWidget()
        self.list = QVBoxLayout(self.list_box)
        self.list.setContentsMargins(0, 0, 0, 0)
        self.list.setSpacing(4)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFixedHeight(132)
        area.setFrameShape(QFrame.NoFrame)
        area.setWidget(self.list_box)
        root.addWidget(area)

        row = QHBoxLayout()
        self.go = QPushButton("go live")
        self.go.setObjectName("go")
        self.go.clicked.connect(self.go_live.emit)
        self.keep = QPushButton("discard")
        self.keep.clicked.connect(self.discard.emit)
        retake = QPushButton("retake room")
        retake.clicked.connect(self.shot.emit)
        for b in (self.go, self.keep, retake):
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        row.addWidget(self.go)
        row.addWidget(self.keep)
        row.addWidget(retake)
        root.addLayout(row)
        self.buttons: dict = {}
        self.set_state("off")

    # ── what the controller tells it ──────────────────────────────────────────

    def set_effects(self, items: list) -> None:
        for button in self.buttons.values():
            button.deleteLater()
        self.buttons = {}
        for key, label in items:
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, k=key: self.picked.emit(k))
            self.list.addWidget(b)
            self.buttons[key] = b

    def show_frame(self, rgb) -> None:
        h, w = rgb.shape[:2]
        img = QImage(rgb.data, w, h, 3 * w, QImage.Format_RGB888).copy()
        self.preview.setPixmap(QPixmap.fromImage(img.scaled(340, 191, Qt.KeepAspectRatio, Qt.SmoothTransformation)))

    def set_state(self, state: str, **info) -> None:
        previewing = state == "preview"
        self.go.setVisible(previewing)
        self.keep.setVisible(previewing)
        for key, b in self.buttons.items():
            b.setObjectName("on" if previewing and key == info.get("effect") else "")
            b.style().unpolish(b)
            b.style().polish(b)
        if state == "arming":
            self.meta.setText("step back so the room is empty — taking the photo")
        elif state == "ready":
            self.meta.setText(f"live · {info.get('budget', 1)} snap left · pick an effect or snap")
        elif state == "running":
            self.meta.setText(f"running {info.get('effect', '')} · {info.get('budget', 1) - info.get('used', 0)} left")
        elif state == "preview":
            self.meta.setText(f"previewing {info.get('title', '')} — Teams still sees you normally")
        elif state == "live":
            self.meta.setText(f"{info.get('effect', 'an effect')} is live · {info.get('budget', 1)} snap left")
        else:
            self.meta.setText("effects off · your plain camera is still on until you press stop")

    def place(self) -> None:
        screen = self.screen().availableGeometry() if self.screen() else None
        if screen is None:
            return
        self.move(screen.center().x() - self.width() // 2,
                  screen.top() + 46)
