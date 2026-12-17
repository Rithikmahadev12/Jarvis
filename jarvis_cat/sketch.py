"""Click-through layer where Jarvis points, circles and draws on your screen."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

LINGER_MS = 12000


class Sketch(QWidget):
    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool | Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.items: list = []
        self._fade = QTimer(self)
        self._fade.setSingleShot(True)
        self._fade.timeout.connect(self.clear)

    def add(self, item: tuple) -> None:
        verb = item[0]
        if verb in ("clear", "erase"):
            self.clear()
            return
        if not self.isVisible():
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            self.setGeometry(screen.geometry())
            self.show()
        self.items.append(item)
        self._fade.start(LINGER_MS)
        self.update()

    def clear(self) -> None:
        self.items.clear()
        self.hide()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setFont(QFont("Segoe UI", 13, QFont.Weight.Bold))
        for verb, a, shot_w, shot_h in self.items:
            sx, sy = self.width() / shot_w, self.height() / shot_h

            def pt(x, y):
                return QPointF(x * sx, y * sy)

            colour = QColor(str(a.get("color", "#00c8ff")))
            if not colour.isValid():
                colour = QColor("#00c8ff")
            if verb in ("highlight", "marker"):
                colour.setAlpha(120)
            p.setPen(QPen(colour, 16 if verb == "marker" else 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.setBrush(Qt.BrushStyle.NoBrush)
            anchor = None
            if "w" in a:
                rect = QRectF(pt(a["x"], a["y"]), pt(a["x"] + a["w"], a["y"] + a["h"]))
                (p.drawEllipse if verb == "ellipse" else p.drawRect)(rect)
                anchor = rect.topLeft()
            elif verb == "circle":
                p.drawEllipse(pt(a["x"], a["y"]), a["r"] * sx, a["r"] * sy)
                anchor = pt(a["x"], a["y"] - a["r"])
            elif verb in ("line", "arrow"):
                start, end = pt(a["x1"], a["y1"]), pt(a["x2"], a["y2"])
                p.drawLine(start, end)
                if verb == "arrow":
                    import math
                    ang = math.atan2(end.y() - start.y(), end.x() - start.x())
                    for side in (2.6, -2.6):
                        p.drawLine(end, end + QPointF(18 * math.cos(ang + side), 18 * math.sin(ang + side)))
                anchor = start
            elif "pts" in a or "moves" in a:
                if "pts" in a:
                    points = a["pts"]
                else:
                    points = [[a["x"], a["y"]]]
                    for dx, dy in a["moves"]:
                        points.append([points[-1][0] + dx, points[-1][1] + dy])
                path = QPainterPath(pt(*points[0]))
                for point in points[1:]:
                    path.lineTo(pt(*point))
                p.drawPath(path)
            elif "x" in a:
                anchor = pt(a["x"], a["y"])
                if verb in ("point_at", "step"):
                    p.drawEllipse(anchor, 16, 16)
            words = a.get("label") or a.get("text") or ""
            if verb == "step":
                words = f"{a.get('n', '')}. {words}".strip()
            if words and anchor is not None and verb != "answer":
                box = p.fontMetrics().boundingRect(0, 0, 420, 200, Qt.TextFlag.TextWordWrap, words)
                box.moveTo(int(anchor.x()) + 12, max(4, int(anchor.y()) - box.height() - 10))
                p.fillRect(box.adjusted(-8, -4, 8, 4), QColor(10, 14, 24, 225))
                p.setPen(QColor("white"))
                p.drawText(box, Qt.TextFlag.TextWordWrap, words)
