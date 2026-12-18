"""First run: what it is, which model, what is sent, and how to start."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget

from .. import voice
from ..recipients import engine_plan
from ..settings import Settings
from . import theme
from .panel import keys_text
from .parts import SHARE_OPTIONS, Choice, ModelForm, Sent, SpeechModel, column, text


class Signs(QWidget):
    """The two pointers you will meet, as they look on the screen."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(142)
        self.setAccessibleName("A hollow arrow only shows a step. A filled arrow does it.")

    def paintEvent(self, _event) -> None:  # noqa: N802
        c, light = theme.colors(), theme.LIGHT
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c.tint))
        p.drawRoundedRect(QRectF(self.rect()), 4, 4)
        for x, y, words, about, hollow in (
            (34, 24, "Press Send", "Hollow: it shows the step", True),
            (self.width() / 2 + 14, 24, "Press Send", "Filled: it does the step", False),
        ):
            theme.draw_pointer(p, QPointF(x, y), 40, light.agent, hollow=hollow)
            p.setFont(theme.sign(18))
            size = QFontMetricsF(p.font()).size(0, words)
            tag = QRectF(x + 42, y + 34, size.width() + 24, size.height() + 12)
            p.setPen(QPen(QColor(light.agent if hollow else "white"), 1.5))
            p.setBrush(QColor("white" if hollow else light.agent))
            p.drawRoundedRect(tag, 4, 4)
            p.setPen(QColor(light.agent if hollow else "white"))
            p.drawText(tag, Qt.AlignmentFlag.AlignCenter, words)
            font = self.font()
            font.setPixelSize(13)
            p.setFont(font)
            p.setPen(QColor(c.text))
            p.drawText(QPointF(x, 124), about)


class Setup(QWidget):
    finished = Signal(object)  # the Settings, agreed to and ready to save

    def __init__(self, settings: Settings) -> None:
        super().__init__()
        self.setObjectName("window")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setWindowTitle("Set up Agentico")
        self.setFixedWidth(520)
        self.settings = Settings(**vars(settings))
        self.pages = QStackedWidget()
        self.back = QPushButton("Back")
        self.next = QPushButton(objectName="primary", default=True)
        self.back.clicked.connect(lambda: self._go(self.pages.currentIndex() - 1))
        self.next.clicked.connect(self._next)
        buttons = QHBoxLayout()
        buttons.addWidget(self.back)
        buttons.addStretch(1)
        buttons.addWidget(self.next)
        body = QVBoxLayout(self)
        body.setContentsMargins(28, 24, 28, 22)
        body.setSpacing(18)
        body.addWidget(self.pages, 1)
        body.addLayout(buttons)

        self.form = ModelForm(self.settings.vendor or "openai", self.settings.model)
        self.form.model.hide()  # the default is right for a first run; Settings has it
        self.form.model_label.hide()
        self.form.changed.connect(self._refresh)
        self.share = Choice(SHARE_OPTIONS, self.settings.share)
        self.share.changed.connect(self._refresh)
        self.sent = Sent()
        self.speech = SpeechModel()
        self.speech.installed.connect(self._refresh)
        self.how = text("")
        keys = keys_text(self.settings.shortcut)
        self._page(
            "Tell your PC what to do",
            Signs(),
            text(f"Hold {keys}, say what you want, then let go. Agentico looks at the screen and takes it from there, "
                 "one step at a time. Its own arrow shows you where."),
            text("It asks before it sends, deletes or pays for anything. Press Esc twice to stop it at any moment."),
        )  # fmt: skip
        self._page("Pick the model that does the thinking", self.form)
        self._page("What leaves this PC", text("What may Agentico look at?", "heading"), self.share, self.sent)
        self._page("Ready", self.how, self.speech)
        self.resize(520, 600)
        self._go(0)

    def _page(self, title: str, *parts: QWidget) -> None:
        inside = QWidget()
        box = column(text(title, "title"), *parts, spacing=14)
        box.addStretch(1)
        inside.setLayout(box)
        inside.setObjectName("window")
        area = QScrollArea(widgetResizable=True, horizontalScrollBarPolicy=Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setWidget(inside)
        self.pages.addWidget(area)

    def _plan(self):
        return engine_plan(self.settings, self.form.read_key, voice.speech_model_ready())

    def _go(self, page: int) -> None:
        self.pages.setCurrentIndex(page)
        self._refresh()
        (self.form.key if page == 1 and self.form.key.isVisibleTo(self) else self.next).setFocus()

    def _refresh(self) -> None:
        s, page = self.settings, self.pages.currentIndex()
        s.vendor, s.share = self.form.vendor, self.share.value
        self.form.model.hide()
        self.form.model_label.hide()
        plan = self._plan()
        self.sent.show_plan(plan, s.share)
        company = bool(s.vendor)
        self.back.setVisible(page > 0)
        self.next.setText(("Set it up", "Continue", "I agree" if company else "Continue", "Open Agentico")[page])
        self.next.setEnabled(page != 1 or self.form.ready)
        talk = (
            f"Hold {keys_text(s.shortcut)} and talk, or click the arrow near the clock and type."
            if plan.stt != "off"
            else "Click the arrow near the clock and type what you want."
        )
        self.how.setText(
            f"{talk}\n\nIt starts in Dry run: it shows each step and changes nothing. "
            "When you trust what you see, switch to Background."
        )
        self.speech.setVisible(company and (plan.stt == "off" or plan.stt.startswith("whisper:")))

    def _next(self) -> None:
        page = self.pages.currentIndex()
        if page == 1:
            self.form.commit()
        if page < 2:
            self._go(page + 1)
        elif page == 2:
            self.settings.accept(self._plan())
            self._go(3)
        else:
            self.settings.setup_done = True
            self.finished.emit(self.settings)
            self.close()
