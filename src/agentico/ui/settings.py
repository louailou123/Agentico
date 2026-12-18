"""The settings window. Nothing changes before Save, and a change that sends
something to another company shows what, and asks, first."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import voice
from ..recipients import VENDORS, engine_plan, needs_consent
from ..settings import Settings
from .parts import SHARE_OPTIONS, Choice, ModelForm, Sent, ShortcutEdit, SpeechModel, column, rule, text

LANGUAGES = (
    ("", "Detect it"), ("ar", "Arabic"), ("zh", "Chinese"), ("nl", "Dutch"), ("en", "English"), ("fr", "French"),
    ("de", "German"), ("hi", "Hindi"), ("it", "Italian"), ("ja", "Japanese"), ("ko", "Korean"), ("pl", "Polish"),
    ("pt", "Portuguese"), ("ru", "Russian"), ("es", "Spanish"), ("tr", "Turkish"), ("uk", "Ukrainian"),
)  # fmt: skip


class SettingsWindow(QWidget):
    saved = Signal(object)

    def __init__(self, settings: Settings) -> None:
        super().__init__()
        self.setObjectName("window")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setWindowTitle("Agentico settings")
        self._old = settings
        self._new = settings

        self.form = ModelForm(settings.vendor, settings.model)
        self.shortcut = ShortcutEdit(settings.shortcut)
        self.shortcut_note = text("Click the box and press the keys you want to hold while you talk.", "muted")
        self.shortcut.refused.connect(self.shortcut_note.setText)
        self.shortcut.picked.connect(lambda _: self.shortcut_note.setText("Works after you save."))
        self.language = QComboBox()
        self.language.setAccessibleName("Language you speak")
        for code, name in LANGUAGES:
            self.language.addItem(name, code)
        self.language.setCurrentIndex(max(0, self.language.findData(settings.language)))
        self.on_pc = QCheckBox("Always turn my speech into text on this PC")
        self.on_pc.setChecked(settings.voice == "pc")
        self.speech = SpeechModel()
        self.share = Choice(SHARE_OPTIONS, settings.share)
        self.drive = QCheckBox("Allow Drive mode")
        self.drive.setChecked(settings.drive_allowed)
        self.save = QPushButton("Save", objectName="primary", default=True)
        self.save.clicked.connect(self._save)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.close)

        inside = QWidget(objectName="window")
        body = column(
            text("Model", "heading"), self.form, rule(),
            text("Talking", "heading"), text("Keys to hold", "muted"), self.shortcut, self.shortcut_note,
            text("Language you speak", "muted"), self.language, self.on_pc, self.speech, rule(),
            text("What it may look at", "heading"), self.share, rule(),
            text("Your mouse and keyboard", "heading"), self.drive,
            text("In Drive mode Agentico moves your real mouse and types on your real keyboard, for apps that "
                 "Background cannot work in. Move the mouse or press a key and it stops.", "muted"),
            spacing=10,
        )  # fmt: skip
        body.setContentsMargins(24, 20, 24, 20)
        body.addStretch(1)
        inside.setLayout(body)
        area = QScrollArea(widgetResizable=True, horizontalScrollBarPolicy=Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setWidget(inside)

        self.sent = Sent()
        self.agree = QPushButton("I agree, save", objectName="primary")
        self.agree.clicked.connect(self._agreed)
        back = QPushButton("Back")
        back.clicked.connect(lambda: self.pages.setCurrentIndex(0))
        ask = QWidget(objectName="window")
        page = column(text("This changes what leaves your PC", "title"), self.sent, spacing=14)
        page.setContentsMargins(24, 20, 24, 20)
        page.addStretch(1)
        ask.setLayout(page)

        self.pages = QStackedWidget()
        for content, buttons in ((area, (cancel, self.save)), (ask, (back, self.agree))):
            row = QHBoxLayout()
            row.setContentsMargins(24, 12, 24, 16)
            row.setSpacing(8)
            row.addStretch(1)
            for b in buttons:
                row.addWidget(b)
            whole = QWidget()
            whole.setLayout(column(content, rule(), row, spacing=0))
            self.pages.addWidget(whole)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.pages)
        self.form.changed.connect(self._check)
        self._check()
        self.resize(500, min(760, self.screen().availableGeometry().height() - 80))

    def _check(self) -> None:
        self.save.setEnabled(self.form.ready)
        vendor = VENDORS.get(self.form.vendor)
        self.on_pc.setVisible(bool(vendor and vendor.transcribes))

    def _save(self) -> None:
        s = Settings(**vars(self._old))
        s.vendor, s.model = self.form.vendor, self.form.model.text().strip()
        s.shortcut, s.language = self.shortcut.value, self.language.currentData()
        s.voice = "pc" if self.on_pc.isChecked() else "auto"
        s.share, s.drive_allowed = self.share.value, self.drive.isChecked()
        s.repair()
        self._new = s
        plan = engine_plan(s, self.form.read_key, voice.speech_model_ready())
        if needs_consent(s, plan):
            self.sent.show_plan(plan, s.share)
            self.pages.setCurrentIndex(1)
            return
        self._finish()

    def _agreed(self) -> None:
        self._new.accept(engine_plan(self._new, self.form.read_key, voice.speech_model_ready()))
        self._finish()

    def _finish(self) -> None:
        self.form.commit()
        self._new.setup_done = True
        self.saved.emit(self._new)
        self.close()
