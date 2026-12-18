"""Guide mode's pen: circles, arrows and boxes over the screen. Clicks go
through it, and it is gone with the next request or after a while."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from ..desktop.win32 import user32
from ..desktop.windows import monitors
from . import theme

STAYS_MS = 45_000


class Ink(QWidget):
    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.NoDropShadowWindowHint,
        )  # fmt: skip
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.shapes: list[tuple[str, list[float], str]] = []
        self._area = (0, 0, 1, 1)  # the screen it covers, in pixels
        self._fade = QTimer(self, singleShot=True, interval=STAYS_MS, timeout=self.clear)

    def add(self, shape: str, points: list[float], label: str) -> None:
        if shape == "clear":
            self.clear()
            return
        x, y = points[:2]
        area = next((m.rect for m in monitors() if m.rect[0] <= x < m.rect[2] and m.rect[1] <= y < m.rect[3]), None)
        if area is None:
            return
        if area != self._area:
            self.shapes, self._area = [], area
        self.shapes = [*self.shapes, (shape, points, label)][-12:]
        if not self.isVisible():
            self.show()
            theme.hide_from_capture(self)
        left, top, right, bottom = area
        if theme.on_windows():
            user32.SetWindowPos(int(self.winId()), -1, left, top, right - left, bottom - top, 0x10)
        self._fade.start()
        self.update()

    def clear(self) -> None:
        self.shapes = []
        self._fade.stop()
        self.hide()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        k = self.devicePixelRatioF()
        p.scale(1 / k, 1 / k)
        p.translate(-self._area[0], -self._area[1])
        for shape, points, label in self.shapes:
            path, at = _path(shape, points)
            p.setBrush(Qt.BrushStyle.NoBrush)
            for color, width in (("white", 8), (theme.LIGHT.agent, 4)):
                pen = QPen(QColor(color), width * k, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
                pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                p.setPen(pen)
                p.drawPath(path)
            if label:
                font = theme.sign(round(15 * k))
                p.setFont(font)
                box = QRectF(p.fontMetrics().boundingRect(label)).adjusted(-10 * k, -5 * k, 10 * k, 5 * k)
                box.moveTopLeft(at + QPointF(0, 8 * k))
                p.setPen(QPen(QColor("white"), 1.5 * k))
                p.setBrush(QColor(theme.LIGHT.agent))
                p.drawRoundedRect(box, 4 * k, 4 * k)
                p.setPen(QColor("white"))
                p.drawText(box, Qt.AlignmentFlag.AlignCenter, label)


def _path(shape: str, v: list[float]) -> tuple[QPainterPath, QPointF]:
    """The line to draw, and where its label goes."""
    path = QPainterPath()
    if shape == "circle":
        x, y, r = v
        path.addEllipse(QPointF(x, y), r, r)
        return path, QPointF(x - r * 0.7, y + r)
    if shape == "box":
        x0, y0, x1, y1 = v
        path.addRoundedRect(QRectF(x0, y0, x1 - x0, y1 - y0), 5, 5)
        return path, QPointF(x0, y1)
    x0, y0, x1, y1 = v
    path.moveTo(x0, y0)
    path.lineTo(x1, y1)
    angle, size = math.atan2(y1 - y0, x1 - x0), max(14.0, min(28.0, math.hypot(x1 - x0, y1 - y0) / 4))
    for side in (2.6, -2.6):
        path.moveTo(x1, y1)
        path.lineTo(x1 + size * math.cos(angle + side), y1 + size * math.sin(angle + side))
    return path, QPointF(x0, y0)
