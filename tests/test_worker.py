"""End to end: the real engine with a scripted model, acting on the test app."""

import time

import pytest
from PySide6.QtCore import QCoreApplication

from agentico import worker as worker_module
from agentico.desktop import windows
from agentico.desktop.real import RealDesktop
from agentico.engine import EnginePlan
from agentico.settings import Settings
from agentico.worker import Worker


@pytest.fixture(scope="module")
def qt():
    from PySide6.QtWidgets import QApplication

    return QCoreApplication.instance() or QApplication([])


class Heard:
    """Every signal a worker sent, in order."""

    def __init__(self, worker, qt):
        self.qt, self.all = qt, []
        for name in ("state", "acting", "ink", "say", "task", "problem", "confirm", "confirm_gone"):
            getattr(worker, name).connect(lambda *a, name=name: self.all.append((name, a)))

    def of(self, name):
        return [a for n, a in self.all if n == name]

    def wait(self, name, check=lambda *_: True, timeout=25):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self.qt.processEvents()
            for a in self.of(name):
                if check(*a):
                    return a
            time.sleep(0.01)
        raise AssertionError(f"no {name}; heard {self.all}")


class SilentRecorder:
    silent = False

    def __init__(self, on_pcm, on_level):
        self.on_pcm = on_pcm

    def start(self):
        for _ in range(20):
            self.on_pcm(b"\1\0" * 960)

    def stop(self):
        pass


@pytest.fixture
def make(qt, tmp_path, monkeypatch):
    made = []

    def make(script, app=None, mode="dry-run", share="app", stt="off", **settings):
        path = tmp_path / "script.txt"
        path.write_text(script, encoding="utf-8")
        env = {"FREEFALL_FAKE_SCRIPT_FILE": str(path)}
        plan = EnginePlan("fake:test", "local", stt, "", env)
        monkeypatch.setattr(worker_module, "engine_plan", lambda *_: plan)

        class OnlyTheTestApp(RealDesktop):
            def front_app(self):
                return app.app if app else None

        w = Worker(OnlyTheTestApp, SilentRecorder, watch_input=False)
        heard = Heard(w, qt)
        w.start(Settings(mode=mode, share=share, setup_done=True, **settings))
        made.append(w)
        return w, heard

    yield make
    for w in made:
        w.quit()


def number(app, name, role=None):
    """The number the model sees for a control of the test app."""
    from concurrent.futures import ThreadPoolExecutor

    def read():
        look = RealDesktop().look(app.app, "app", "background")
        return next(e["n"] for e in look.table if e.get("title") == name and role in (None, e["role"]))

    with ThreadPoolExecutor(1) as pool:
        return pool.submit(read).result()


def test_background_does_a_task_in_the_app(make, app):
    field, button = number(app, "Name", "field"), number(app, "Say hello")
    in_front = windows.user32.GetForegroundWindow()
    w, heard = make(
        f'say "On it."\ntype #{field} "Zoé مرحبا"\npress #{button}\n---\ndone "Said hello to Zoé."\n', app, "background"
    )
    w.ask("say hello to Zoé")
    assert heard.wait("task", lambda title, state, note: state == "done")[0] == "say hello to Zoé"
    assert app.saw("hello") == "hello 'Zoé مرحبا'"
    assert heard.of("say")[0] == ("On it.",)
    assert [a[2] for a in heard.of("acting") if a[2]][:2] == ["Type “Zoé مرحبا”", "Press Say hello"]
    heard.wait("state", lambda s: s == "idle")
    assert heard.of("problem") == []
    if windows.user32.IsWindow(in_front):
        assert not windows.in_front(app.app)


def test_dry_run_changes_nothing(make, app):
    field, button = number(app, "Name", "field"), number(app, "Say hello")
    w, heard = make(f'type #{field} "x"\npress #{button}\ndone "Would say hello."\n', app)
    w.ask("say hello")
    heard.wait("task", lambda title, state, note: state == "done")
    assert len(heard.of("acting")) >= 2
    time.sleep(0.3)
    assert not any(line.startswith(("name", "hello")) for line in app.lines)


def test_a_delete_button_asks_first_and_no_means_no(make, app):
    button = number(app, "Delete everything")
    w, heard = make(f"press #{button}\n---\ndone \"Left it.\"\n", app, "background")
    w.ask("clean up")
    key, question, seconds = heard.wait("confirm")
    assert "Delete everything" in question and seconds == 60
    heard.wait("state", lambda s: s == "waiting")
    w.answer(key, False)
    heard.wait("confirm_gone")
    heard.wait("state", lambda s: s == "idle", timeout=30)
    assert "dialog" not in app.lines


def test_stop_ends_a_running_task(make, app):
    field = number(app, "Name", "field")
    w, heard = make("wait 10000\n" + f'type #{field} "too late"\n', app, "background")
    w.ask("wait a while")
    heard.wait("state", lambda s: s == "working")
    time.sleep(0.3)
    w.stop()
    assert heard.wait("task", lambda title, state, note: state == "stopped", timeout=5)
    time.sleep(0.5)
    assert not any("too late" in line for line in app.lines)


def test_the_engine_dying_is_told_and_the_next_request_works(make, app):
    w, heard = make("wait 10000\n", app, "background")
    w.ask("one")
    heard.wait("state", lambda s: s == "working")
    w._engine._proc.kill()
    assert "engine stopped" in heard.wait("problem")[0]
    heard.wait("state", lambda s: s == "idle")
    heard.all.clear()
    w.ask("two")
    heard.wait("state", lambda s: s == "working")


def test_the_app_closing_is_told(make, app):
    w, heard = make("wait 10000\n", app, "background")
    w.ask("one")
    heard.wait("state", lambda s: s == "working")
    app.close()
    assert "was closed" in heard.wait("problem")[0]


def test_nothing_is_looked_at_before_the_user_agreed(make, app, monkeypatch):
    monkeypatch.setattr(worker_module, "needs_consent", lambda *_: True)
    w, heard = make('done "x"\n', app)
    w.ask("anything")
    assert "accept" in heard.wait("problem")[0]
    assert w._engine is None and w._desktop is None


def test_voice_off_says_so(make, app):
    w, heard = make('done "x"\n', app)
    w.talk(True)
    assert "Voice is off" in heard.wait("problem")[0]


def test_a_tap_on_the_talk_keys_is_explained(make, app):
    w, heard = make('done "x"\n', app, stt="whisper:small")
    w.talk(True)
    w.talk(False, 0.05)
    assert "Hold" in heard.wait("problem")[0]
    heard.wait("state", lambda s: s == "idle")

