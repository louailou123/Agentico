"""The windows, with a stand-in for the worker. They are laid out and clicked
for real, but never appear on the screen."""

import time

import pytest
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from agentico import keys
from agentico.settings import Settings
from agentico.ui import app as app_module
from agentico.ui.confirm import Confirm, question
from agentico.ui.parts import ModelForm, ShortcutEdit, SpeechModel, what_is_sent
from agentico.ui.settings import SettingsWindow
from agentico.ui.setup import Setup


@pytest.fixture(scope="session")
def qt():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def out_of_sight(qt, monkeypatch):
    """Keys in memory, and no window on the user's screen."""
    saved = {}
    monkeypatch.setattr(keys, "read", saved.get)
    monkeypatch.setattr(keys, "save", saved.__setitem__)
    monkeypatch.setattr(keys, "delete", lambda v: saved.pop(v, None))
    from PySide6.QtWidgets import QWidget

    real = QWidget.setVisible

    def show(self):
        self.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        real(self, True)

    monkeypatch.setattr(QWidget, "show", show)
    return saved


@pytest.fixture
def stored(out_of_sight):
    return out_of_sight


class FakeWorker(QObject):
    state = Signal(str)
    acting = Signal(object, object, str)
    ink = Signal(str, list, str)
    say = Signal(str)
    task = Signal(str, str, str)
    problem = Signal(str)
    confirm = Signal(str, str, float)
    confirm_gone = Signal(str)
    level = Signal(float)
    shortcut_taken = Signal(str)
    consent_needed = Signal()

    def __init__(self):
        super().__init__()
        self.calls = []

    def __getattr__(self, name):
        if name in ("start", "configure", "ask", "stop", "answer", "quit"):
            return lambda *a: self.calls.append((name, *a))
        raise AttributeError(name)


@pytest.fixture
def make(qt):
    made = []

    def make(**settings):
        if settings:
            Settings(**settings).save()
        a = app_module.App(qt, FakeWorker(), tray=False)
        made.append(a)
        a.opened = []  # the panel closes itself when another window is in front, as while somebody uses the PC
        real = a.panel.open
        a.panel.open = lambda: (a.opened.append(1), real())
        a.start()
        return a

    yield make
    for a in made:
        a.companion.hide_now()
        a.confirm._clock.stop()
        a.offer._close()
        for w in (a.panel, a.confirm, a.ink, a.window):
            if w is not None:
                w.hide()
        a._server.close()


READY = {"vendor": "openai", "setup_done": True, "accepted": ["OpenAI: voice"]}


# ---------------------------------------------------------------------- first run
def test_setup_needs_a_key_and_an_agreement(qt, stored):
    s = Setup(Settings())
    done = []
    s.finished.connect(done.append)
    s.show()
    s.next.click()
    assert not s.next.isEnabled(), "continued without a key"
    s.form.key.setText("  sk-test  ")
    s.next.click()
    assert stored == {"openai": "sk-test"} and s.form.key.text() == ""
    assert s.next.text() == "I agree" and s.settings.accepted == []
    s.next.click()
    assert s.settings.accepted == ["OpenAI: voice"] and done == []
    s.next.click()
    assert done[0].setup_done and done[0].vendor == "openai" and done[0].mode == "dry-run"


def test_setup_closed_halfway_agrees_to_nothing(qt, make, stored):
    a = make()
    assert isinstance(a.window, Setup)
    a.window.form.key.setText("sk-test")
    a.window.next.click(), a.window.next.click()
    a.window.close()
    assert not Settings.load().setup_done and Settings.load().accepted == []
    a.open()
    assert isinstance(a.window, Setup) and a.window.isVisible() and not a.panel.isVisible()


def test_demo_needs_no_key(qt, make):
    a = make()
    a.window.next.click()
    a.window.form.choice.pick("")
    for _ in range(3):
        a.window.next.click()
    assert a.settings.setup_done and a.settings.vendor == ""
    QTest.qWait(30)
    assert a.opened and "Nothing leaves" in a.panel.sends.text()


def test_a_pasted_key_is_not_given_to_another_company(qt, stored):
    f = ModelForm("openai")
    f.key.setText("sk-openai")
    f.choice.pick("anthropic")
    f.commit()
    assert stored == {} and not f.ready


def test_the_page_names_what_is_sent():
    from agentico.engine import EnginePlan

    def words(*plan, share="screen"):
        return " ".join(f"{h}: {' '.join(lines)}" for h, lines in what_is_sent(EnginePlan(*plan), share))

    openai = words("openai:gpt-6-luna", "local", "openai:gpt-4o-mini-transcribe")
    assert "OpenAI gets" in openai and "Your voice, while you hold" in openai and "Whatever is open" in openai
    local = words("anthropic:claude-opus-5-5", "local", "whisper:small", share="app")
    assert "Anthropic gets: Pictures of the app" in local and "text on this PC" in local
    assert words("fake:demo", "local", "off").startswith("Nothing leaves this PC")


# ---------------------------------------------------------------------- settings
def test_another_company_is_agreed_to_first(qt, stored):
    stored["openai"] = "a"
    w = SettingsWindow(Settings(**READY))
    saved = []
    w.saved.connect(saved.append)
    w.form.choice.pick("anthropic")
    assert not w.save.isEnabled()
    w.form.key.setText("sk-ant")
    w.save.click()
    assert saved == [] and stored == {"openai": "a"} and w.pages.currentIndex() == 1
    w.agree.click()
    assert saved[0].vendor == "anthropic" and "Anthropic" in saved[0].accepted and stored["anthropic"] == "sk-ant"


def test_a_change_that_sends_nothing_new_just_saves(qt, stored):
    stored["openai"] = "a"
    w = SettingsWindow(Settings(**READY))
    saved = []
    w.saved.connect(saved.append)
    w.language.setCurrentIndex(w.language.findData("ar"))
    w.drive.setChecked(True)
    w.save.click()
    assert saved[0].language == "ar" and saved[0].drive_allowed


def test_taking_drive_back_leaves_drive_mode(qt, stored):
    stored["openai"] = "a"
    w = SettingsWindow(Settings(**READY, mode="drive", drive_allowed=True))
    saved = []
    w.saved.connect(saved.append)
    w.drive.setChecked(False)
    w.save.click()
    assert saved[0].mode == "dry-run"


def press(edit, vk, mods):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent

    edit.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, 0, mods, 0, vk, 0))


def test_picking_talk_keys(qt):
    e = ShortcutEdit("ctrl+shift+space")
    refused = []
    e.refused.connect(refused.append)
    m = Qt.KeyboardModifier
    press(e, 0x31, m.ControlModifier | m.ShiftModifier)  # the key left of é: & on a French keyboard
    assert e.value == "ctrl+shift+1" and e.text() == "Ctrl+Shift+1"
    press(e, 0x11, m.ControlModifier)  # Ctrl alone, on the way down
    press(e, 0x41, m.ControlModifier | m.AltModifier)
    assert e.value == "ctrl+shift+1" and "AltGr" in refused[0]


def test_a_failed_download_says_why_and_can_be_tried_again(qt):
    def install(progress):
        progress(0.5)
        raise RuntimeError("No internet connection.")

    s = SpeechModel(lambda: False, install)
    s.button.click()
    end = time.monotonic() + 5
    while "No internet" not in s.about.text() and time.monotonic() < end:
        QTest.qWait(10)
    assert "No internet" in s.about.text() and s.button.isEnabled()


# ---------------------------------------------------------------------- the question
@pytest.fixture
def ask(qt):
    by_agent = []
    c = Confirm(lambda: bool(by_agent))
    c.by_agent, c.got = by_agent, []
    c.answered.connect(lambda key, yes: c.got.append((key, yes)))
    c.ask("k", 'press #4 (button "Send")', 60)
    yield c
    c._close()


def click(button):
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)


def test_a_click_that_was_already_on_its_way_does_not_count(ask):
    click(ask.allow)
    assert ask.got == []
    QTest.qWait(550)
    click(ask.allow)
    assert ask.got == [("k", True)] and not ask.isVisible()


def test_the_agent_cannot_answer_itself(ask):
    QTest.qWait(550)
    ask.by_agent.append(1)
    click(ask.allow)
    assert ask.got == []


def test_keys_never_answer(ask):
    QTest.qWait(550)
    for key in (Qt.Key.Key_Return, Qt.Key.Key_Space):
        QTest.keyClick(ask.allow, key)
        QTest.keyClick(ask, key)
    assert ask.got == []


def test_time_running_out_is_a_no(ask):
    ask._ends = time.monotonic() - 1
    ask._tick()
    assert ask.got == [("k", False)]


@pytest.mark.parametrize(
    "summary, words",
    [
        ('press #4 (button "Send")', "Press the button “Send”?"),
        ("press cmd+return", "Press Cmd+Enter?"),
        ('type "battlefield 1\\n"', "Type “battlefield 1” and press Enter?"),
        ('type #26 "hi"', "Type “hi”?"),
        ("press return (the focused element is unknown)", "Press Enter? I can't tell what it will do there."),
        (
            'press return (the focused element is combobox "Message", where Return may send)',
            "Press Enter in “Message”? It may send what is written there.",
        ),
        ("something new", "Go ahead with this?\nsomething new"),
    ],
)
def test_the_question_in_plain_words(summary, words):
    assert question(summary) == words


# ---------------------------------------------------------------------- the app
def test_a_request_from_the_panel(qt, make):
    a = make(**READY)
    a.open()
    a.panel.request.setPlainText("open my mail")
    QTest.keyClick(a.panel.request, Qt.Key.Key_Return)
    assert ("ask", "open my mail") in a.worker.calls and not a.panel.isVisible()
    a.panel._submit()  # nothing typed
    assert sum(c[0] == "ask" for c in a.worker.calls) == 1


def test_drive_needs_permission_and_demo_cannot_act(qt, make):
    a = make(**READY)
    a.pick_mode("drive")
    assert a.settings.mode == "dry-run" and "Settings" in a.panel.problem.text()
    a.pick_mode("background")
    assert a.settings.mode == "background" == Settings.load().mode
    a.use(Settings(setup_done=True, mode="background"))
    assert a.settings.mode == "dry-run"


def test_the_companion_through_a_task(qt, make):
    a = make(**READY, mode="guide")
    w, c = a.worker, a.companion
    w.state.emit("thinking")
    assert c.isVisible() and c.state == "thinking" and c.target is None
    w.state.emit("working")
    w.acting.emit(400, 300, "Press Send")
    assert (c.target, c.text, c.hollow) == ((400, 300), "Press Send", True)
    w.confirm.emit("k", 'press #4 (button "Send")', 60.0)
    w.state.emit("waiting")
    assert c.state == "waiting" and a.confirm.isVisible()
    w.confirm_gone.emit("k")
    assert not a.confirm.isVisible() and c.state == "working"
    w.task.emit("send it", "done", "Sent it.")
    w.state.emit("idle")
    assert c.isVisible() and c.text == "Sent it." and not a.panel.stop.isVisibleTo(a.panel)
    w.state.emit("thinking")
    assert c.state == "thinking"
    w.state.emit("idle")
    assert not c.isVisible()


def test_saying_no_is_not_shown_as_an_error(qt, make):
    a = make(**READY)
    a.worker.state.emit("working")
    a.worker.confirm.emit("k", "press return", 60.0)
    a.confirm.cancel.click()
    assert ("answer", "k", False) in a.worker.calls
    a.worker.problem.emit("Task stopped: command failed or denied")
    a.worker.task.emit("t", "stopped", "Task stopped: command failed or denied")
    a.worker.state.emit("idle")
    assert a.companion.text == "You said no, so I stopped." and not a.panel.problem.isVisibleTo(a.panel)


def test_an_answer_stays_long_enough_to_read(qt, make):
    a = make(**READY, mode="guide")
    c, w = a.companion, a.worker
    w.state.emit("thinking")
    w.say.emit("It is under Display.")
    w.acting.emit(400, 300, "Display")
    assert c.words == "It is under Display." and c.target == (400, 300)
    w.task.emit("where is it", "done", "")
    w.state.emit("idle")
    assert c.isVisible() and c.words
    c._was_read()
    assert not c.isVisible()


def test_after_reading_the_step_shows_again(qt, make):
    a = make(**READY)
    c, w = a.companion, a.worker
    w.state.emit("working")
    w.say.emit("First the name.")
    w.acting.emit(400, 300, "Type “Zoé”")
    c._was_read()
    assert c.isVisible() and (c.words, c.text) == ("", "Type “Zoé”")
    w.say.emit("Now this.")
    w.problem.emit("The engine does not answer.")
    assert (c.words, c.text) == ("", "The engine does not answer.")


def test_a_second_launch_opens_the_first(qt, make):
    assert not app_module.already_running()
    a = make(**READY)
    assert app_module.already_running()
    end = time.monotonic() + 3
    while not a.opened and time.monotonic() < end:
        QTest.qWait(10)
    assert a.opened


def test_windows_leaves_our_windows_out_of_screenshots(qt, make):
    """Asks Windows itself."""
    import ctypes

    a = make(**READY)
    a.open()
    a.companion.show_state("thinking")
    a.confirm.ask("k", "x", 60)
    a.ink.add("box", [10, 10, 60, 60], "here")
    for w in (a.panel, a.companion, a.confirm, a.ink):
        got = ctypes.c_uint()
        ctypes.windll.user32.GetWindowDisplayAffinity(ctypes.c_void_p(int(w.winId())), ctypes.byref(got))
        assert got.value == 0x11, type(w).__name__


# ---------------------------------------------------------------------- after a dry run
def dry_run(a, words="open the calculator"):
    w = a.worker
    w.state.emit("thinking")
    w.task.emit(words, "active", "")
    w.state.emit("working")
    w.say.emit("The result is 84")
    w.task.emit(words, "done", "Calculated 84")
    w.state.emit("idle")


def test_a_dry_run_never_claims_it_did_something(qt, make):
    a = make(**READY)
    dry_run(a)
    shown = f"{a.companion.words} {a.companion.text} {a.panel.task_note.text()}"
    assert "Nothing was changed" in shown and "84" not in shown and "Done" not in shown


def test_a_dry_run_can_be_done_for_real(qt, make):
    a = make(**READY)
    dry_run(a)
    assert a.offer.isVisible() and "open the calculator" in a.offer._text.text()
    QTest.qWait(550)
    click(a.offer.allow)
    assert a.settings.mode == "background" and ("ask", "open the calculator") in a.worker.calls
    names = [c[0] for c in a.worker.calls]
    assert names.index("configure") < names.index("ask")


def test_turning_the_offer_down_changes_nothing(qt, make):
    a = make(**READY)
    dry_run(a)
    QTest.qWait(550)
    click(a.offer.cancel)
    assert a.settings.mode == "dry-run" and not any(c[0] == "ask" for c in a.worker.calls)
    dry_run(a)
    a.worker.state.emit("thinking")  # something new was asked
    assert not a.offer.isVisible()


def test_no_offer_when_it_really_ran_or_cannot(qt, make):
    a = make(**READY, mode="background")
    dry_run(a)
    assert not a.offer.isVisible() and a.companion.words == "The result is 84"
    a.use(Settings(setup_done=True))  # the demo
    dry_run(a)
    assert not a.offer.isVisible()


def test_a_problem_shown_is_also_in_the_log(qt, make, caplog):
    a = make(**READY)
    a.worker.problem.emit("Gemini error: 429")
    assert "Gemini error: 429" in caplog.text
