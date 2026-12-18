"""Puts the tray icon, the windows and the worker together."""

from __future__ import annotations

import ctypes
import hashlib
import logging
import time

from freefall.home import home
from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget

from .. import keys, voice
from ..recipients import engine_plan, recipients
from ..settings import Settings
from . import theme
from .companion import RESULTS, Companion
from .confirm import Confirm
from .ink import Ink
from .panel import MODE_NAMES, Panel, keys_text
from .settings import SettingsWindow
from .setup import Setup



log = logging.getLogger("agentico")
OFFER = "offer"
NOTHING_DONE = "Nothing was changed."


def _door() -> str:
    """The name under which a running Agentico can be found, one per data folder."""
    return "agentico-" + hashlib.sha256(str(home()).lower().encode()).hexdigest()[:16]


def already_running() -> bool:
    """Another Agentico is open: ask it to show itself."""
    ctypes.windll.user32.AllowSetForegroundWindow(-1)  # so its panel can come to the front
    s = QLocalSocket()
    s.connectToServer(_door())
    if not s.waitForConnected(500):
        return False
    s.write(b"open")
    s.waitForBytesWritten(500)
    s.disconnectFromServer()
    return True


class App(QObject):
    def __init__(self, qt: QApplication, worker, *, tray: bool = True) -> None:
        super().__init__()
        self.qt, self.worker = qt, worker
        self.settings = Settings.load()
        qt.setQuitOnLastWindowClosed(False)
        qt.setStyle("Fusion")
        qt.setWindowIcon(theme.icon())
        self._dress()
        QGuiApplication.styleHints().colorSchemeChanged.connect(lambda _: self._dress())

        self.panel, self.companion, self.ink, self.confirm = Panel(), Companion(), Ink(), Confirm()
        self.offer = Confirm(yes="Do it", no="Not now", ending="Closes", asks=False)
        self._asked = ""  # the last request as it was typed
        self.window: QWidget | None = None  # setup or settings
        self._asking = False
        self._said_no_at = -9.0

        self.panel.asked.connect(self.ask)
        self.panel.stopped.connect(worker.stop)
        self.panel.mode_picked.connect(self.pick_mode)
        self.panel.settings_wanted.connect(self.open_settings)
        self.confirm.answered.connect(self._answered)
        self.offer.answered.connect(self._offer_answered)
        worker.state.connect(self._state)
        worker.acting.connect(self._acting)
        worker.ink.connect(self.ink.add)
        worker.say.connect(self.companion.say)
        worker.task.connect(self._task)
        worker.problem.connect(self._problem)
        worker.confirm.connect(self._confirm)
        worker.confirm_gone.connect(self._confirm_gone)
        worker.level.connect(self.companion.level)
        worker.shortcut_taken.connect(self._shortcut_taken)

        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._second_launch)
        self._server.listen(_door())

        self.tray = QSystemTrayIcon(theme.icon(), self)
        self._icons = {None: theme.icon(), "busy": theme.icon(busy=True), "ask": theme.icon(needs_you=True)}
        self._menu = QMenu()
        for words, what in (("Open Agentico", self.open), ("Stop", worker.stop), ("Settings", self.open_settings)):
            self._menu.addAction(QAction(words, self._menu, triggered=lambda _=False, what=what: what()))
        self._menu.addSeparator()
        self._menu.addAction(QAction("Quit", self._menu, triggered=lambda _=False: self.quit()))
        self.tray.setContextMenu(self._menu)
        self.tray.activated.connect(self._tray_clicked)
        self._busy = False
        self._refresh()
        if tray:
            self.tray.show()

    # ------------------------------------------------------------------ start and end
    def start(self) -> None:
        self.worker.start(self.settings)
        if not self.settings.setup_done:
            self.open_setup()

    def quit(self) -> None:
        self.tray.hide()
        for w in (self.panel, self.companion, self.ink, self.confirm, self.offer, self.window):
            if w is not None:
                w.hide()
        self.worker.quit()
        self._server.close()
        self.qt.quit()

    # ------------------------------------------------------------------ windows
    def open(self) -> None:
        if not self.settings.setup_done:
            self.open_setup()
        elif not self.panel.isVisible():
            self._refresh()
            self.panel.open()

    def open_setup(self) -> None:
        if self._front(Setup):
            return
        self._show(Setup(self.settings)).finished.connect(self._set_up)

    def open_settings(self) -> None:
        if not self.settings.setup_done:
            self.open_setup()
            return
        self.panel.hide()
        if not self._front(SettingsWindow):
            self._show(SettingsWindow(self.settings)).saved.connect(self.use)

    def _front(self, kind: type) -> bool:
        if not isinstance(self.window, kind) or not self.window.isVisible():
            return False
        self.window.raise_()
        self.window.activateWindow()
        return True

    def _show(self, window):
        if self.window is not None:
            self.window.close()
            self.window.deleteLater()
        self.window = window
        window.show()
        theme.hide_from_capture(window)  # it can show which company you use
        window.raise_()
        window.activateWindow()
        return window

    def _set_up(self, settings: Settings) -> None:
        self.use(settings)
        QTimer.singleShot(0, self.open)

    def use(self, settings: Settings) -> None:
        settings.repair()
        self.settings = settings
        settings.save()
        self.worker.configure(settings)
        self._refresh()

    def pick_mode(self, mode: str) -> None:
        s = self.settings
        problem = ""
        if not s.vendor and mode in ("background", "drive"):
            problem = f"The demo only shows steps. Pick a model in Settings to use {MODE_NAMES[mode]}."
        elif mode == "drive" and not s.drive_allowed:
            problem = "Drive uses your real mouse and keyboard. Allow it in Settings first."
        if problem:
            self.panel.show_problem(problem)
        elif mode != s.mode:
            s = Settings(**vars(s))
            s.mode = mode
            self.use(s)
        self._refresh()

    def _refresh(self) -> None:
        s = self.settings
        if not s.vendor and s.mode in ("background", "drive"):
            s.mode = "dry-run"  # the built-in demo cannot act
        plan = engine_plan(s, keys.read, voice.speech_model_ready())
        to = " and ".join(r.company for r in recipients(plan))
        what = "the app you are using" if s.share == "app" else "your screen"
        self.panel.show_settings(
            s.mode, s.shortcut, plan.stt != "off",
            f"While a task runs, {to} sees {what}." if to else "Demo. Nothing leaves this PC.",
        )  # fmt: skip
        self._badge()

    def _dress(self) -> None:
        self.qt.setStyleSheet(theme.style())

    def _second_launch(self) -> None:
        while s := self._server.nextPendingConnection():
            s.disconnected.connect(s.deleteLater)
            self.open()

    def _tray_clicked(self, why) -> None:
        if why not in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            return
        # Pressing the icon already closed an open panel: do not open it again.
        if time.monotonic() - self.panel.hidden_at > 0.3:
            self.open()

    # ------------------------------------------------------------------ a task
    @property
    def _hollow(self) -> bool:
        return self.settings.mode in ("dry-run", "guide")

    def ask(self, words: str) -> None:
        self._asked = words
        self.ink.clear()
        self.companion.hide_now()
        self.worker.ask(words)

    def _state(self, state: str) -> None:
        self._busy = state != "idle"
        self.panel.show_busy(self._busy)
        self._badge()
        c = self.companion
        if state in ("listening", "thinking"):
            self.offer.gone(OFFER)
        if state == "listening":
            self._asked = ""
            self.ink.clear()
        if state == "idle":
            if c.state not in RESULTS:
                c.show_state("idle")
        elif state == "working":
            c.go(None, None, "", hollow=self._hollow)
        elif state != "waiting":
            c.show_state(state, hollow=self._hollow)

    def _acting(self, x, y, label: str) -> None:
        self.companion.go(x, y, label, hollow=self._hollow)

    def _task(self, title: str, state: str, note: str) -> None:
        dry = state == "done" and self.settings.mode == "dry-run"
        if dry:
            note = NOTHING_DONE  # the model writes as if its steps had run
        self.panel.show_task(title, "dry" if dry else state, note)
        if dry:
            self.companion.hush()
            self.companion.show_state("done", f"That was a dry run. {NOTHING_DONE}", hollow=True)
            if self.settings.vendor:
                self._asked = self._asked or title
                short = title if len(title) <= 90 else title[:88] + "…"
                words = f"That was a dry run. {NOTHING_DONE}\nDo “{short}” now? Agentico then stays in Background mode."
                self.offer.put(OFFER, words, 45)
        elif state == "done":
            self.companion.show_state("done", note or "Done", hollow=self._hollow)
        elif state == "stopped" and self.companion.state not in ("problem", "stopped"):
            self.companion.show_state("stopped")

    def _offer_answered(self, _key: str, yes: bool) -> None:
        if yes and self._asked:
            self.pick_mode("background")
            self.ask(self._asked)

    def _problem(self, words: str) -> None:
        if words.startswith("Task stopped") and time.monotonic() - self._said_no_at < 5:
            log.info("stopped: the user said no")
            self.companion.show_state("stopped", "You said no, so I stopped.")
            return
        log.error("shown to the user: %s", words)
        self.companion.show_state("problem", words)
        self.panel.show_problem(words)

    def _confirm(self, key: str, summary: str, seconds: float) -> None:
        self._asking = True
        self._badge()
        self.companion.show_state("waiting")
        self.confirm.ask(key, summary, seconds)

    def _confirm_gone(self, key: str) -> None:
        self._asking = False
        self._badge()
        self.confirm.gone(key)
        if self.companion.state == "waiting":
            self.companion.go(None, None, "", hollow=self._hollow)

    def _answered(self, key: str, yes: bool) -> None:
        self._said_no_at = -9.0 if yes else time.monotonic()
        self.worker.answer(key, yes)

    def _shortcut_taken(self, shortcut: str) -> None:
        words = f"Another program already uses {keys_text(shortcut)}. Choose other talk keys in Settings."
        self.panel.show_problem(words)
        self.tray.showMessage("Agentico", words, theme.icon(), 8000)

    def _badge(self) -> None:
        self.tray.setIcon(self._icons["ask" if self._asking else "busy" if self._busy else None])
        doing = "waiting for your answer" if self._asking else "working" if self._busy else MODE_NAMES[self.settings.mode]
        self.tray.setToolTip(f"Agentico: {doing}")
