"""The small panel above the tray: type a request, pick the mode, see and stop
the current task."""

from __future__ import annotations

import time

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import theme

MODES = (
    ("dry-run", "Dry run", "Shows each step and where it would act. Changes nothing."),
    ("background", "Background", "Works in the app you were using while you keep your mouse and keyboard."),
    ("drive", "Drive", "Uses your real mouse and keyboard. Move the mouse to take over."),
    ("guide", "Guide", "Shows you how and where. You do the clicking."),
)
MODE_NAMES = {key: name for key, name, _ in MODES}


def keys_text(shortcut: str) -> str:
    return "+".join(p.capitalize() for p in shortcut.split("+"))


class _Request(QPlainTextEdit):
    submitted = Signal()

    def keyPressEvent(self, e) -> None:  # noqa: N802
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.submitted.emit()
        else:
            super().keyPressEvent(e)


class Panel(QWidget):
    asked = Signal(str)
    stopped = Signal()
    mode_picked = Signal(str)
    settings_wanted = Signal()

    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setObjectName("window")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setWindowTitle("Agentico")
        self.setFixedWidth(400)
        self.hidden_at = 0.0
        head = QHBoxLayout()
        title = QLabel("What should I do?", objectName="title")
        settings = QPushButton("Settings", objectName="link")
        settings.clicked.connect(self.settings_wanted)
        head.addWidget(title, 1)
        head.addWidget(settings)

        self.request = _Request()
        self.request.setAccessibleName("Your request")
        self.request.setTabChangesFocus(True)
        self.request.setFixedHeight(76)
        self.request.submitted.connect(self._submit)
        self.request.textChanged.connect(self._typed)

        self._buttons = QButtonGroup(self, exclusive=True)
        modes = QHBoxLayout()
        modes.setSpacing(0)
        for i, (key, name, about) in enumerate(MODES):
            b = QPushButton(name, objectName="mode", checkable=True)
            b.setProperty("edge", {0: "left", len(MODES) - 1: "right"}.get(i, ""))
            b.setAccessibleDescription(about)
            b.setProperty("mode", key)
            b.clicked.connect(lambda _=False, key=key: self.mode_picked.emit(key))
            self._buttons.addButton(b)
            modes.addWidget(b, 1)
        self.about = QLabel(objectName="muted", wordWrap=True)
        self.start = QPushButton("Start", objectName="primary")
        self.start.clicked.connect(self._submit)
        go = QHBoxLayout()
        go.addWidget(self.about, 1)
        go.addSpacing(12)
        go.addWidget(self.start, 0, Qt.AlignmentFlag.AlignBottom)

        self.task = QFrame()
        self.task_title = QLabel(objectName="heading", wordWrap=True)
        self.task_note = QLabel(objectName="muted", wordWrap=True)
        for label in (self.task_title, self.task_note):
            label.setTextFormat(Qt.TextFormat.PlainText)
        self.stop = QPushButton("Stop")
        self.stop.clicked.connect(self.stopped)
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addWidget(self.task_title)
        words.addWidget(self.task_note)
        row = QHBoxLayout(self.task)
        row.setContentsMargins(0, 0, 0, 0)
        row.addLayout(words, 1)
        row.addWidget(self.stop, 0, Qt.AlignmentFlag.AlignTop)
        self.task.hide()

        self.problem = QLabel(objectName="problem", wordWrap=True)
        self.problem.setTextFormat(Qt.TextFormat.PlainText)
        self.problem.hide()
        self.sends = QLabel(objectName="muted", wordWrap=True)

        body = QVBoxLayout(self)
        body.setContentsMargins(18, 16, 18, 14)
        body.setSpacing(10)
        body.addLayout(head)
        body.addWidget(self.problem)
        body.addWidget(self.request)
        body.addLayout(modes)
        body.addLayout(go)
        body.addWidget(QFrame(objectName="rule"))
        body.addWidget(self.task)
        body.addWidget(self.sends)
        self._typed()

    # ------------------------------------------------------------------ filled in by the app
    def show_settings(self, mode: str, shortcut: str, voice: bool, sends: str) -> None:
        for b in self._buttons.buttons():
            b.setChecked(b.property("mode") == mode)
        self.about.setText(next(about for key, _, about in MODES if key == mode))
        hint = f"Type here, or hold {keys_text(shortcut)} and talk" if voice else "Type here and press Enter"
        self.request.setPlaceholderText(hint)
        self.sends.setText(sends)

    def show_task(self, title: str, state: str, note: str) -> None:
        self.task_title.setText(title)
        words = {"active": "Working on it", "queued": "Next", "done": "Done", "dry": "Dry run", "stopped": "Stopped"}.get(state, state)
        self.task_note.setText(f"{words}. {note}" if note and state != "stopped" else words)
        self.task.show()
        self.adjustSize()

    def show_busy(self, busy: bool) -> None:
        self.stop.setVisible(busy)
        if busy:
            self.problem.hide()

    def show_problem(self, text: str) -> None:
        self.problem.setText(text)
        self.problem.show()
        self.adjustSize()

    # ------------------------------------------------------------------ itself
    def open(self) -> None:
        self.adjustSize()
        screen = QGuiApplication.screenAt(self.cursor().pos()) or QGuiApplication.primaryScreen()
        r = screen.availableGeometry()
        self.move(r.right() - self.width() - 12, r.bottom() - self.height() - 12)
        self.show()
        theme.round_corners(self)
        theme.hide_from_capture(self)
        self.raise_()
        self.activateWindow()
        self.request.setFocus()

    def _typed(self) -> None:
        self.start.setEnabled(bool(self.request.toPlainText().strip()))

    def _submit(self) -> None:
        text = self.request.toPlainText().strip()
        if text:
            self.request.clear()
            self.hide()  # before it looks: the app under the panel gets its place back
            self.asked.emit(text)

    def keyPressEvent(self, e) -> None:  # noqa: N802
        if e.key() == Qt.Key.Key_Escape:
            self.hide()
        else:
            super().keyPressEvent(e)

    def hideEvent(self, e) -> None:  # noqa: N802
        self.hidden_at = time.monotonic()
        super().hideEvent(e)

    def event(self, e) -> bool:
        if e.type() == QEvent.Type.WindowDeactivate:
            self.hide()  # like every other flyout near the clock
        return super().event(e)
