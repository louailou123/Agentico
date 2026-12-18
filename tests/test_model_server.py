"""The way real use goes: a model behind HTTP, the whole screen shared,
Background mode. The model is a small server in this test that answers with
fixed lines, and keeps what it was sent so the test can look at it."""

import base64
import ctypes
import io
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PIL import Image
from test_worker import Heard, SilentRecorder, qt  # noqa: F401

from agentico import worker as worker_module
from agentico.desktop import launch, windows
from agentico.desktop.real import RealDesktop
from agentico.engine import EnginePlan
from agentico.settings import Settings
from agentico.worker import Worker


class ModelServer:
    def __init__(self):
        self.requests, self.replies = [], []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                self._send(b'{"data": [{"id": "test"}], "models": []}', "application/json")

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if "messages" not in body:
                    return self._send(b"{}", "application/json")
                outer.requests.append(body)
                reply = outer.replies.pop(0) if outer.replies else lambda _: 'done "ok"\n'
                chunk = {"choices": [{"index": 0, "delta": {"content": reply(outer.text(-1))}}]}
                self._send(f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode(), "text/event-stream")

            def _send(self, data, kind):
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.http.server_port}/v1"

    def _parts(self, i):
        for m in self.requests[i]["messages"]:
            if isinstance(m["content"], str):
                yield {"type": "text", "text": m["content"]}
            else:
                yield from m["content"]

    def text(self, i):
        return "\n".join(p["text"] for p in self._parts(i) if p["type"] == "text")

    def pictures(self, i):
        urls = [p["image_url"]["url"] for p in self._parts(i) if p["type"] == "image_url"]
        return [Image.open(io.BytesIO(base64.b64decode(u.partition(",")[2]))).convert("RGB") for u in urls]


@pytest.fixture
def model(qt, app, monkeypatch):  # noqa: F811
    server = ModelServer()
    plan = EnginePlan("ollama:test", "local", "off", "", {"FREEFALL_OLLAMA_BASE_URL": server.url})
    monkeypatch.setattr(worker_module, "engine_plan", lambda *_: plan)
    made = []

    def start(mode="background", share="screen", **settings):
        class OnlyTheTestApp(RealDesktop):
            def front_app(self):
                return app.app

        w = Worker(OnlyTheTestApp, SilentRecorder, watch_input=False)
        heard = Heard(w, qt)
        w.start(Settings(mode=mode, share=share, setup_done=True, **settings))
        made.append(w)
        return w, heard

    server.start = start
    yield server
    for w in made:
        w.quit()
    server.http.shutdown()


def find(text, control):
    """The number the model was given for a control, such as `field "Name"`."""
    return re.search(rf"^#(\d+) {re.escape(control)}", text, re.M)[1]


def test_a_task_on_the_whole_screen(model, app):
    model.replies = [
        lambda t: f'type #{find(t, 'field "Name"')} "Zoé مرحبا"\npress #{find(t, 'button "Say hello"')}\n',
        lambda t: 'done "Said hello."\n',
    ]
    w, heard = model.start()
    w.ask("greet Zoé")
    note = heard.wait("task", lambda title, state, note: state in ("done", "stopped"))
    assert note[1] == "done", heard.all
    assert app.saw("hello") == "hello 'Zoé مرحبا'"
    assert heard.of("problem") == []
    # The second question to the model shows what came of the first answer.
    assert "Zoé مرحبا" in model.text(1)


def test_what_the_model_is_sent(model, app):
    model.replies = [lambda t: 'done "ok"\n']
    w, heard = model.start()
    w.ask("just look")
    heard.wait("task", lambda title, state, note: state == "done")
    text, (picture, *_) = model.text(0), model.pictures(0)
    assert "just look" in text and 'open "' in text
    assert "hunter2" not in text, "the password in the test window"
    screen = windows.monitor_of(app.app).rect
    assert abs(picture.width / picture.height - (screen[2] - screen[0]) / (screen[3] - screen[1])) < 0.02


def test_one_app_shared_means_nothing_else_is_named(model, app, make_app):
    make_app("A private window", 700, 500)
    model.replies = [lambda t: 'done "ok"\n']
    w, heard = model.start(share="app")
    w.ask("just look")
    heard.wait("task", lambda title, state, note: state == "done")
    assert "A private window" not in json.dumps(model.requests)
    (picture, *_) = model.pictures(0)
    left, top, right, bottom = windows.rect_of(app.hwnd)
    assert abs(picture.width / picture.height - (right - left) / (bottom - top)) < 0.03


def test_guide_points_and_never_acts(model, app):
    model.replies = [
        lambda t: f'say "Type your name here."\npoint_at #{find(t, 'field "Name"')} "here"\npress #{find(t, 'button "Say hello"')}\n',
        lambda t: 'done "ok"\n',
    ]
    w, heard = model.start(mode="guide")
    w.ask("how do I say hello")
    heard.wait("say")
    heard.wait("state", lambda s: s == "idle")
    assert not any(line.startswith("hello") for line in app.lines)


def test_nothing_is_typed_into_a_page_the_model_has_not_seen(model, app, monkeypatch):
    """Models write `open`, `wait` and `type` in one go. The typing used to ask
    the user a question about a page nobody had looked at."""
    opened = launch.Opened("url", app.app, "https://example.com")
    monkeypatch.setattr(launch, "open_target", lambda *a, **k: opened)
    model.replies = [
        lambda t: 'open "https://example.com"\nwait 50\ntype "lost\\n"\npress #1\ndone "Did it."\n',
        lambda t: f'type #{find(t, 'field "Name"')} "seen"\ndone "ok"\n',
    ]
    w, heard = model.start()
    w.ask("open the page and type")
    note = heard.wait("task", lambda title, state, note: state in ("done", "stopped"))
    assert note[1:] == ("done", "ok"), heard.all
    assert heard.of("confirm") == [] and heard.of("problem") == []
    assert "look at the page" in model.text(1) and "user interrupted" not in model.text(1)
    assert app.saw("name 'seen'") and not any("lost" in line for line in app.lines)


PAUSE = [("Pause (k)", "press"), ("Mettre en pause (k)", "click")]


def rename_button(app, name):
    button = ctypes.windll.user32.FindWindowExW(app.hwnd, None, "BUTTON", "Say hello")
    ctypes.windll.user32.SendMessageW(button, 0x000C, 0, ctypes.c_wchar_p(name))  # WM_SETTEXT


@pytest.mark.parametrize("name, how", PAUSE)
def test_a_video_that_plays_is_not_paused_by_mistake(model, app, name, how):
    """Asked to play a video, Gemini pressed Pause ten times out of ten, and said it was playing."""
    rename_button(app, name)

    def press(text):
        if how == "press":
            return f"press #{find(text, f'button "{name}"')}\ndone \"Playing.\"\n"
        x, y = re.search(rf'button "{re.escape(name)}" @(\d+),(\d+)', text).groups()
        return f'click {x} {y} left\ndone "Playing."\n'

    model.replies = [press, lambda t: 'done "It was playing already."\n']
    w, heard = model.start()
    w.ask("play the video")
    note = heard.wait("task", lambda title, state, note: state in ("done", "stopped"))
    assert note[1:] == ("done", "It was playing already."), heard.all
    assert "it is playing now" in model.text(1) and "user interrupted" not in model.text(1)
    assert heard.of("confirm") == [] and heard.of("problem") == []
    assert not any(line.startswith("hello") for line in app.lines)


def test_a_video_is_paused_when_the_model_means_it(model, app):
    rename_button(app, "Pause (k)")
    press = lambda t: f"press #{find(t, 'button "Pause (k)"')}\ndone \"Paused.\"\n"  # noqa: E731
    model.replies = [press, press]
    w, heard = model.start()
    w.ask("pause the video")
    note = heard.wait("task", lambda title, state, note: state in ("done", "stopped"))
    assert note[1:] == ("done", "Paused."), heard.all
    app.saw("hello")


@pytest.mark.parametrize("name", ["Pause updates for 1 week", "Pausanias", "Play (k)", "Hello"])
def test_other_buttons_are_not_taken_for_pause(name):
    from freefall.server.dispatch import _PAUSE

    assert not _PAUSE.match(name)
