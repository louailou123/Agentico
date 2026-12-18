"""Pieces that both the setup and the settings window use."""

from __future__ import annotations

import threading
from collections.abc import Callable

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from .. import keys, voice
from ..desktop.monitor import _KEYS, parse_shortcut
from ..engine import EnginePlan
from ..recipients import VENDORS, recipients

DEMO = ""
_BY_CODE = {code: name for name, code in _KEYS.items()}


def text(words: str, name: str = "") -> QLabel:
    label = QLabel(words, wordWrap=True, objectName=name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def rule() -> QFrame:
    return QFrame(objectName="rule")


def column(*parts, spacing: int = 8) -> QVBoxLayout:
    box = QVBoxLayout()
    box.setContentsMargins(0, 0, 0, 0)
    box.setSpacing(spacing)
    for p in parts:
        box.addWidget(p) if isinstance(p, QWidget) else box.addLayout(p)
    return box


class Choice(QWidget):
    """Radio buttons, each with a line that says what it means."""

    changed = Signal()

    def __init__(self, options: list[tuple[str, str, str]], value: str) -> None:
        super().__init__()
        self._group = QButtonGroup(self)
        body = column(spacing=4)
        self.setLayout(body)
        self._values: dict[QRadioButton, str] = {}
        for key, name, about in options:
            b = QRadioButton(name)
            b.setAccessibleDescription(about)
            b.setChecked(key == value)
            b.toggled.connect(lambda on: self.changed.emit() if on else None)
            self._group.addButton(b)
            self._values[b] = key
            body.addWidget(b)
            if about:
                note = text(about, "muted")
                note.setContentsMargins(27, 0, 0, 6)
                body.addWidget(note)

    @property
    def value(self) -> str:
        return self._values[self._group.checkedButton()]

    def pick(self, value: str) -> None:
        next(b for b, v in self._values.items() if v == value).setChecked(True)


class ModelForm(QWidget):
    """Which company's model, and its key."""

    changed = Signal()

    def __init__(self, vendor: str, model: str = "") -> None:
        super().__init__()
        options = [
            (key, v.label, "Understands speech too." if v.transcribes else "") for key, v in VENDORS.items()
        ]
        options.append((DEMO, "Demo", "No key and nothing sent. It points at one thing on your screen and stops there."))
        self.choice = Choice(options, vendor)
        self.key = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        self.key.setAccessibleName("API key")
        self.key_label = text("", "muted")
        self.get_key = QPushButton(objectName="link")
        self.get_key.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(VENDORS[self.vendor].key_url)))
        self.forget = QPushButton("Delete the saved key", objectName="link")
        self.forget.clicked.connect(self._forget)
        self.model_label = text("Model name", "muted")
        self.model = QLineEdit(model)
        self.model.setAccessibleName("Model")
        links = QHBoxLayout()
        links.addWidget(self.get_key)
        links.addSpacing(16)
        links.addWidget(self.forget)
        links.addStretch(1)
        self.setLayout(column(self.choice, self.key, links, self.key_label, self.model_label, self.model))
        self.choice.changed.connect(self._picked)
        self.key.textChanged.connect(self.changed)
        self.model.textChanged.connect(self.changed)
        self._show()

    @property
    def vendor(self) -> str:
        return self.choice.value

    def read_key(self, vendor: str) -> str | None:
        """The key as it will be after saving."""
        return (self.key.text().strip() if vendor == self.vendor else "") or keys.read(vendor)

    @property
    def ready(self) -> bool:
        return self.vendor == DEMO or bool(self.read_key(self.vendor))

    def commit(self) -> None:
        """Store the pasted key, and forget it here."""
        key = self.key.text().strip()
        if key and self.vendor != DEMO:
            keys.save(self.vendor, key)
        self.key.clear()
        self._show()

    def _forget(self) -> None:
        keys.delete(self.vendor)
        self._show()
        self.changed.emit()

    def _picked(self) -> None:
        self.key.clear()  # a key belongs to one company
        self.model.clear()
        self._show()
        self.changed.emit()

    def _show(self) -> None:
        vendor = VENDORS.get(self.vendor)
        saved = vendor is not None and keys.read(self.vendor) is not None
        for part in (self.key, self.key_label, self.get_key, self.model, self.model_label):
            part.setVisible(vendor is not None)
        self.forget.setVisible(saved)
        if vendor is None:
            return
        self.key.setPlaceholderText(
            "A key is saved. Paste another to replace it." if saved else f"Paste your {vendor.label} API key"
        )
        self.get_key.setText(f"Get a key from {vendor.label}")
        self.key_label.setText(
            f"The key stays in Windows Credential Manager. {vendor.label} bills you for what Agentico uses."
        )
        self.model.setPlaceholderText(vendor.default_model)


def what_is_sent(plan: EnginePlan, share: str) -> list[tuple[str, list[str]]]:
    """(heading, lines) for the page the user agrees to."""
    out = []
    for r in recipients(plan):
        lines = [
            "Pictures of the app you are using, while a task runs" if share == "app"
            else "Pictures of the screen you are working on, while a task runs. Whatever is open on it can be seen",
            "The text and buttons of the app it works in",
            "What you ask for",
        ]  # fmt: skip
        if "voice" in r.gets:
            lines.append("Your voice, while you hold the talk keys")
        out.append((f"{r.company} gets", lines))
    if not out:
        return [("Nothing leaves this PC", ["Demo runs a short script that is built in"])]
    never = ["Password fields. They are painted over in every picture", "Anything at all while no task runs"]
    if plan.stt.startswith("whisper:"):
        never.insert(0, "Your voice. It is turned into text on this PC")
    return [*out, ("Never sent", never)]


class Sent(QWidget):
    """Who gets what. Filled in again whenever a choice changes it."""

    def __init__(self) -> None:
        super().__init__()
        self._body = column(spacing=6)
        self.setLayout(self._body)

    def show_plan(self, plan: EnginePlan, share: str) -> None:
        while item := self._body.takeAt(0):
            item.widget().hide()
            item.widget().deleteLater()
        for heading, lines in what_is_sent(plan, share):
            title = text(heading, "heading")
            title.setContentsMargins(0, 6, 0, 0)
            self._body.addWidget(title)
            for line in lines:
                label = text(f"{line}.")
                label.setContentsMargins(0, 0, 0, 2)
                self._body.addWidget(label)


SHARE_OPTIONS = [
    ("screen", "The whole screen", "It can open apps and move between them."),
    ("app", "Only the app I'm using", "It sees and works in that app alone, even when other windows cover it."),
]


class SpeechModel(QWidget):
    """Download the model that turns speech into text on this PC."""

    installed = Signal()
    _progress = Signal(int)
    _ended = Signal(str)

    def __init__(
        self, ready: Callable[[], bool] = voice.speech_model_ready, install=voice.install_speech_model,
        remove=voice.remove_speech_model,
    ) -> None:  # fmt: skip
        super().__init__()
        self._ready, self._install, self._remove = ready, install, remove
        self.about = text("", "muted")
        self.button = QPushButton()
        self.button.clicked.connect(self._clicked)
        self.bar = QProgressBar(textVisible=False, maximum=1000)
        row = QHBoxLayout()
        row.addWidget(self.button)
        row.addStretch(1)
        self.setLayout(column(self.about, self.bar, row))
        self._progress.connect(self.bar.setValue)
        self._ended.connect(self._done)
        self._show()

    def _show(self, problem: str = "") -> None:
        ready = self._ready()
        size = voice.speech_model_size() / 1e6
        self.bar.hide()
        self.button.setEnabled(True)
        self.button.setText("Remove it" if ready else f"Download ({size:.0f} MB)")
        self.about.setText(
            problem
            or ("The speech model is on this PC. Your voice stays here." if ready
                else "To talk with your voice staying on this PC, download a speech model from Hugging Face.")
        )  # fmt: skip

    def _clicked(self) -> None:
        if self._ready():
            self._remove()
            self._show()
            self.installed.emit()
            return
        self.button.setEnabled(False)
        self.button.setText("Downloading")
        self.bar.setValue(0)
        self.bar.show()
        threading.Thread(target=self._download, name="speech-model", daemon=True).start()

    def _download(self) -> None:
        problem = ""
        try:
            self._install(lambda part: self._progress.emit(int(part * 1000)))
        except Exception as exc:  # LocalSpeechError is written for the user; the rest is rare
            problem = str(exc) or "The download failed. Try again."
        try:
            self._ended.emit(problem)
        except RuntimeError:
            pass  # the window is gone

    def _done(self, problem: str) -> None:
        self._show(problem)
        if not problem:
            self.installed.emit()


class ShortcutEdit(QLineEdit):
    """Click it and press the keys."""

    picked = Signal(str)
    refused = Signal(str)

    def __init__(self, value: str) -> None:
        super().__init__(readOnly=True)
        self.setAccessibleName("Talk keys")
        self.value = value
        self._write()

    def _write(self) -> None:
        self.setText("+".join(p.capitalize() for p in self.value.split("+")))

    def keyPressEvent(self, e) -> None:  # noqa: N802
        mods = e.modifiers()
        held = [
            name
            for name, flag in (
                ("ctrl", Qt.KeyboardModifier.ControlModifier), ("alt", Qt.KeyboardModifier.AltModifier),
                ("shift", Qt.KeyboardModifier.ShiftModifier), ("win", Qt.KeyboardModifier.MetaModifier),
            )
            if mods & flag
        ]  # fmt: skip
        # By its code, not its letter: Shift+1 types other characters on a French keyboard.
        key = _BY_CODE.get(e.nativeVirtualKey())
        if key == "tab" and not set(held) - {"shift"}:
            super().keyPressEvent(e)
            return
        if key is None or e.isAutoRepeat():
            return
        shortcut = "+".join([*held, key])
        try:
            parse_shortcut(shortcut)
        except ValueError as exc:
            self.refused.emit(str(exc))
            return
        self.value = shortcut
        self._write()
        self.picked.emit(shortcut)
