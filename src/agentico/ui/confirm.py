"""The question before anything that sends, deletes or pays.

It never takes the keyboard, so nothing you are typing can answer it. Clicks
count only after half a second, and never when the agent made them. When time
runs out the answer is Cancel.
"""

from __future__ import annotations

import re
import time

from freefall._win32 import OUR_TAG
from PySide6.QtCore import QEvent, QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget

from ..desktop.win32 import GWL_EXSTYLE, WS_EX_NOACTIVATE, user32
from . import theme

ARMED_AFTER_S = 0.5


def question(summary: str) -> str:
    """What the engine asks, in plain words: `press #4 (button "Send")`."""
    m = re.match(r'^(press|click)\b[^(]*\((\w+) "(.+?)"(?: in (?:dialog|the dialog) "?(.+?)"?)?\)$', summary)
    if m:
        kind = {"menuitem": "menu item", "field": "field"}.get(m[2], m[2])
        about = f"\n{m[4]}" if m[4] else ""
        return f"Press the {kind} “{m[3]}”?{about}"
    m = re.match(r'^type (?:#\d+ )?"(.+)"', summary, re.S)
    if m:
        text = m[1].removesuffix("\\n")
        return f"Type “{text}”{' and press Enter' if text != m[1] else ''}?"
    m = re.match(r'^press return \(the focused element is \w+ "(.+?)"', summary)
    if m:
        return f"Press Enter in “{m[1]}”? It may send what is written there."
    if summary == "press return (the focused element is unknown)":
        return "Press Enter? I can't tell what it will do there."
    m = re.match(r"^press ([\w+]+)(?: \((.+)\))?$", summary)
    if m:
        keys = "+".join(k.capitalize() for k in m[1].split("+")).replace("Return", "Enter")
        return f"Press {keys}{f' on {m[2]}' if m[2] else ''}?"
    return f"Go ahead with this?\n{summary}"


class Confirm(QWidget):
    answered = Signal(str, bool)

    def __init__(
        self, clicked_by_agent=lambda: user32.GetMessageExtraInfo() & 0xFFFFFFFF == OUR_TAG,
        *, yes: str = "Allow", no: str = "Cancel", ending: str = "Cancels", asks: bool = True,
    ) -> None:  # fmt: skip
        super().__init__(
            None,
            Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )  # fmt: skip
        self.setObjectName("window")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._by_agent = clicked_by_agent
        self._ending = ending
        # Amber: the task waits for you. Otherwise it is only an offer.
        self._hue = theme.LIGHT.ask if asks else theme.LIGHT.agent
        self._arrow = "#8A5A00" if asks else theme.LIGHT.agent
        self._key = ""
        self._shown = self._ends = 0.0
        self._seconds = 60.0
        self._text = QLabel(wordWrap=True, objectName="heading")
        self._text.setTextFormat(Qt.TextFormat.PlainText)  # it can hold text from a web page
        self._left = QLabel(objectName="muted")
        self._bar = QProgressBar(textVisible=False, maximum=1000)
        self._bar.setStyleSheet(f"QProgressBar::chunk {{ background: {self._hue}; }}")
        self.cancel = QPushButton(no)
        self.allow = QPushButton(yes, objectName="primary")
        for b, yes in ((self.cancel, False), (self.allow, True)):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.installEventFilter(self)
            b.clicked.connect(lambda _=False, yes=yes: self._clicked(yes))
            b.setMinimumWidth(96)
        row = QHBoxLayout()
        row.addWidget(self._left, 1)
        row.addWidget(self.cancel)
        row.addWidget(self.allow)
        body = QVBoxLayout(self)
        body.setContentsMargins(58, 16, 18, 16)
        body.setSpacing(12)
        body.addWidget(self._text)
        body.addWidget(self._bar)
        body.addLayout(row)
        self.setFixedWidth(460)
        self._clock = QTimer(self, interval=100, timeout=self._tick)

    def ask(self, key: str, summary: str, seconds: float) -> None:
        self.put(key, question(summary), seconds)

    def put(self, key: str, words: str, seconds: float) -> None:
        self._key, self._seconds = key, seconds
        self._shown = time.monotonic()
        self._ends = self._shown + seconds
        self._text.setText(words)
        self._tick()
        self.adjustSize()
        area = QGuiApplication.screenAt(self.cursor().pos()) or QGuiApplication.primaryScreen()
        r = area.availableGeometry()
        self.move(r.center().x() - self.width() // 2, r.bottom() - self.height() - 28)
        self.show()
        if theme.on_windows():
            hwnd = int(self.winId())
            user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE) | WS_EX_NOACTIVATE)
            theme.round_corners(self)
            theme.hide_from_capture(self)
        self._clock.start()

    def gone(self, key: str) -> None:
        if key == self._key:
            self._close()

    def _close(self) -> None:
        self._key = ""
        self._clock.stop()
        self.hide()

    def eventFilter(self, _button, event) -> bool:  # noqa: N802
        """Drop a press that does not count, so it never becomes a click."""
        if event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            return time.monotonic() - self._shown < ARMED_AFTER_S or self._by_agent()
        return event.type() in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease, QEvent.Type.Shortcut)

    def _clicked(self, yes: bool) -> None:
        key = self._key
        if key:
            self._close()
            self.answered.emit(key, yes)

    def _tick(self) -> None:
        left = self._ends - time.monotonic()
        if left <= 0:
            self._clicked(False)
            return
        self._left.setText(f"{self._ending} in {left:.0f} s")
        self._bar.setValue(round(1000 * left / self._seconds))

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(0, 0, 6, self.height(), self._hue)
        theme.draw_pointer(p, QPointF(22, 20), 24, self._arrow)
