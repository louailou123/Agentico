"""The agent's own pointer: beside yours while it listens and thinks, then at
the place where it acts. A small window that clicks go straight through."""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from ..desktop.win32 import user32
from ..desktop.windows import monitors, pointer
from . import theme

SIZE = 26  # the arrow
MAX_TEXT_WIDTH = 300
BESIDE = (18, 22)  # from the user's pointer, at 100%
RESULTS = ("done", "stopped", "problem")  # shown for a while, then gone


def _time_to_read(words: str) -> int:
    """Milliseconds, at about three words a second."""
    return int(min(12.0, 2.5 + len(words.split()) / 3) * 1000)


class Companion(QWidget):
    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.NoDropShadowWindowHint,
        )  # fmt: skip
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAccessibleName("Agentico")
        self.state = "idle"
        self.text = ""  # the label of the state or the step
        self.words = ""  # what the agent is telling you; shown instead while there is some
        self.hollow = False  # a dry run: it only shows
        self.target: tuple[float, float] | None = None  # screen pixels; None: beside the user's pointer
        self.at: list[float] | None = None
        self._flip_x = self._flip_y = False
        self._level = 0.0
        self._arrived = 0.0
        self._tick = QTimer(self, interval=16, timeout=self._move)
        self._leave = QTimer(self, singleShot=True, timeout=self.hide_now)
        self._read = QTimer(self, singleShot=True, timeout=self._was_read)
        self._hidden_from_capture = False

    # ------------------------------------------------------------------ what to show
    def show_state(self, state: str, text: str = "", *, hollow: bool = False) -> None:
        """listening | thinking | working | waiting | done | stopped | problem | idle"""
        self.state, self.hollow = state, hollow
        self._leave.stop()
        if state not in ("thinking", "working", "done", "idle"):
            self._stop_saying()  # these cannot wait
        if state == "idle":
            if not self.words:
                self.hide_now()
            return
        if state in ("listening", "thinking"):
            self.target = None
        self.text = text or {"listening": "Listening", "waiting": "Waiting for your answer", "stopped": "Stopped"}.get(state, "")
        self._resize()
        self._appear()
        if state in RESULTS and not self.words:
            self._leave.start(_time_to_read(self.text))

    def go(self, x: float | None, y: float | None, text: str, *, hollow: bool = False) -> None:
        """Fly to a place on the screen and say what happens there."""
        if x is not None:
            self.target = (x, y)
            self._arrived = 0.0
        self.state, self.hollow = "working", hollow
        self._leave.stop()
        if text:
            self.text = text
        self._resize()
        self._appear()

    def say(self, words: str) -> None:
        """The agent tells you something. It stays until you had time to read
        it, while the arrow goes on with the work."""
        self._leave.stop()
        self.words = words
        self._resize()
        self._appear()
        self._read.start(_time_to_read(words))

    def hush(self) -> None:
        """Take back what it is saying."""
        self._stop_saying()

    def _stop_saying(self) -> None:
        self._read.stop()
        self.words = ""

    def _was_read(self) -> None:
        self.words = ""
        if self.state == "idle" or (self.state == "done" and self.text == "Done"):
            self.hide_now()
            return
        self._resize()
        self.update()
        if self.state in RESULTS:
            self._leave.start(_time_to_read(self.text))

    def level(self, value: float) -> None:
        self._level = max(value, self._level * 0.8)

    def hide_now(self) -> None:
        self._tick.stop()
        self._leave.stop()
        self._stop_saying()
        self.hide()
        self.target = self.at = None
        self.state, self.text = "idle", ""

    # ------------------------------------------------------------------ moving
    def _appear(self) -> None:
        if self.at is None:
            self.at = list(self._goal())
        if not self.isVisible():
            self._place()
            self.show()
            if not self._hidden_from_capture:
                self._hidden_from_capture = theme.hide_from_capture(self)
        self._tick.start()
        self.update()

    def _goal(self) -> tuple[float, float]:
        if self.target is not None:
            return self.target
        x, y = pointer()
        k = self.devicePixelRatioF()
        return x + BESIDE[0] * k, y + BESIDE[1] * k

    def _move(self) -> None:
        goal = self._goal()
        dx, dy = goal[0] - self.at[0], goal[1] - self.at[1]
        if abs(dx) + abs(dy) < 1.5 or not theme.animations_on():
            self.at = list(goal)
            if self.target is not None and not self._arrived:
                self._arrived = time.monotonic()
        else:
            self.at[0] += dx * 0.24
            self.at[1] += dy * 0.24
        self._place()
        if self.state in ("listening", "thinking") or time.monotonic() - self._arrived < 0.4:
            self.update()
        if self.state == "listening":
            self._level *= 0.9

    def _place(self) -> None:
        x, y = self.at
        k = self.devicePixelRatioF()
        w, h = self.width() * k, self.height() * k
        area = next((m.rect for m in monitors() if m.rect[0] <= x < m.rect[2] and m.rect[1] <= y < m.rect[3]), None)
        flip_x = bool(area) and x + w > area[2]
        flip_y = bool(area) and y + h > area[3]
        if (flip_x, flip_y) != (self._flip_x, self._flip_y):
            self._flip_x, self._flip_y = flip_x, flip_y
            self.update()
        tip = self._tip()
        if theme.on_windows():
            left, top = round(x - tip.x() * k), round(y - tip.y() * k)
            user32.SetWindowPos(int(self.winId()), -1, left, top, 0, 0, 0x1 | 0x10)  # on top, no size, no focus
        else:
            self.move(round(x - tip.x()), round(y - tip.y()))

    # ------------------------------------------------------------------ drawing
    def _font(self):
        return theme.sign(14)

    def _text_rect(self) -> QRectF:
        box = QRectF(0, 0, MAX_TEXT_WIDTH, 400)
        flags = Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft
        return QFontMetricsF(self._font()).boundingRect(box, flags, self.words or self.text)

    def _tag_size(self) -> QSize:
        if self._thinks:
            return QSize(46, 26)
        r = self._text_rect()
        extra = 34 if self.state == "listening" else 0
        return QSize(math.ceil(r.width()) + 22 + extra, math.ceil(r.height()) + 12)

    def _has_tag(self) -> bool:
        return bool(self.words or self.text) or self.state == "thinking"

    @property
    def _thinks(self) -> bool:
        return self.state == "thinking" and not self.words

    def _resize(self) -> None:
        tag = self._tag_size() if self._has_tag() else QSize(0, 0)
        # The label tucks in under the arrow's tail, so the two read as one sign.
        self.resize(7 + max(SIZE + 5, 17 + tag.width()), 7 + max(SIZE + 5, 23 + tag.height()))

    def _tip(self) -> QPointF:
        """Where in the window the arrow's tip is: mirrored near the edges of the screen."""
        return QPointF(self.width() - 7 if self._flip_x else 7, self.height() - 7 if self._flip_y else 7)

    def paintEvent(self, _event) -> None:  # noqa: N802
        c = theme.LIGHT  # the same on light and dark apps: it sits on top of both
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        tip = self._tip()
        p.save()
        p.translate(tip)
        p.scale(-1 if self._flip_x else 1, -1 if self._flip_y else 1)
        since = time.monotonic() - self._arrived if self._arrived else 9
        if self.target is not None and since < 0.4 and not self.hollow:
            # One ring where it lands, so the eye finds the place.
            color = QColor(c.agent)
            color.setAlphaF(max(0.0, 1 - since / 0.4))
            p.setPen(QPen(color, 2.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(0, 0), 6 * since / 0.4, 6 * since / 0.4)
        ask = self.state == "waiting" or self.state == "problem"
        theme.draw_pointer(p, QPointF(0, 0), SIZE, "#8A5A00" if ask else c.agent, hollow=self.hollow)
        p.restore()
        if not self._has_tag():
            return
        size = self._tag_size()
        x = 0 if self._flip_x else self.width() - size.width()
        y = 0 if self._flip_y else self.height() - size.height()
        tag = QRectF(x + 1, y + 1, size.width() - 2, size.height() - 2)
        plain = bool(self.words) or self.hollow
        back = QColor(c.ask if ask else "white" if plain else c.agent)
        front = QColor(c.on_ask if ask else c.text if self.words else c.agent if plain else "white")
        path = QPainterPath()
        path.addRoundedRect(tag, 4, 4)
        p.setPen(QPen(QColor(c.agent) if plain else QColor("white"), 1.5))
        p.setBrush(back)
        p.drawPath(path)
        p.setPen(front)
        inner = tag.adjusted(10, 5, -10, -5)
        if self._thinks:
            self._dots(p, tag, front)
            return
        if self.state == "listening":
            self._bars(p, inner, front)
            inner.setLeft(inner.left() + 34)
        p.setFont(self._font())
        p.setPen(front)
        p.drawText(inner, Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.words or self.text)

    def _dots(self, p: QPainter, tag: QRectF, color: QColor) -> None:
        t = time.monotonic() * 3 if theme.animations_on() else 0
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(3):
            dot = QColor(color)
            dot.setAlphaF(0.45 + 0.55 * max(0.0, math.cos(t - i * 0.9)))
            p.setBrush(dot)
            p.drawEllipse(QPointF(tag.center().x() + (i - 1) * 9, tag.center().y()), 2.6, 2.6)

    def _bars(self, p: QPainter, inner: QRectF, color: QColor) -> None:
        """How loud you are: proof that it hears you."""
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        for i, weight in enumerate((0.5, 0.85, 1.0, 0.7, 0.45)):
            h = 3 + 13 * min(1.0, self._level * weight * 1.4)
            p.drawRoundedRect(QRectF(inner.left() + i * 5.2, inner.center().y() - h / 2, 3, h), 1.5, 1.5)
