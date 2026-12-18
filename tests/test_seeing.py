"""What Agentico sees: windows, pictures, controls. Acts on nothing."""

import io
import json
import os
import time

import pytest
from fixture_app import SECRET
from freefall.act.mapping import Mapping
from freefall.elements import parse_table
from PIL import Image

from agentico.desktop import capture, controls, windows
from agentico.desktop.win32 import user32


def picture(shot):
    return Image.open(io.BytesIO(shot.jpeg)).convert("RGB")


@pytest.fixture(scope="module")
def reader():
    return controls.Reader()


def by_name(reading, name):
    return next(c for c in reading.controls if c.name == name)


def test_finds_the_app_and_its_window(app):
    assert windows.still_running(app.app)
    (w,) = windows.app_windows(app.app)
    assert w.hwnd == app.hwnd and w.rect[2] - w.rect[0] > 400
    app.close()
    assert not windows.still_running(app.app)
    assert windows.app_windows(app.app) == []


def test_a_reused_process_id_is_not_the_same_app(app):
    other = windows.App(app.app.pid, app.app.started + 1, app.app.exe, app.app.name)
    assert not windows.still_running(other) and windows.app_windows(other) == []


def test_lists_controls_with_role_name_and_state(app, reader):
    r = reader.read(app.app)
    hello = by_name(r, "Say hello")
    assert (hello.role, hello.enabled) == ("button", True)
    assert [c.role for c in r.controls if c.name == "Name"] == ["field", "text"]
    assert by_name(r, "Nothing yet").role == "text"


def test_password_field_is_never_listed(app, reader):
    r = reader.read(app.app)
    assert SECRET not in repr(r)
    assert "Password" not in [c.name for c in r.controls if c.role == "field"]
    assert len(r.passwords) == 1


def test_password_is_painted_over_in_the_picture(app, reader):
    r = reader.read(app.app)
    region = windows.app_windows(app.app)[0].rect
    for shot in (capture.screen(region, r.passwords), capture.app_only(app.app, r.passwords)):
        im = picture(shot)
        x0, y0, x1, y1 = (round(v) for v in shot.to_shot(r.passwords[0]))
        crop = im.crop((x0 + 2, y0 + 2, x1 - 2, y1 - 2))
        assert max(hi for _, hi in crop.getextrema()) < 40


def test_app_only_shows_the_app_even_when_covered(make_app, reader):
    below = make_app("Below", 220, 160)
    make_app("Above", 220, 160)
    time.sleep(0.3)
    shot = capture.app_only(below.app, [])
    im = picture(shot)
    b = by_name(reader.read(below.app), "Say hello")
    x0, y0, x1, y1 = (round(v) for v in shot.to_shot(b.rect))
    assert im.crop((x0, y0, x1, y1)).convert("L").getextrema()[0] < 120, "the button's text is not in the picture"


def test_no_window_no_picture(app):
    app.close()
    assert capture.app_only(app.app, []) is None


def test_a_control_maps_from_the_picture_back_to_its_real_place(app, reader):
    r = reader.read(app.app)
    shot = capture.screen(windows.monitor_of(app.app).rect, r.passwords)
    table, refs = controls.table(r, shot)
    b = next(e for e in table if e.get("title") == "Say hello")
    real = by_name(r, "Say hello").rect
    m = Mapping(shot.width, shot.height, *shot.origin_size)
    x, y = m.to_global(b["x"] + b["w"] // 2, b["y"] + b["h"] // 2)
    assert refs[b["n"]].name == "Say hello"
    assert abs(x - (real[0] + real[2]) / 2) < 3 and abs(y - (real[1] + real[3]) / 2) < 3


def test_the_engine_accepts_the_table(app, reader):
    shot = capture.screen(windows.monitor_of(app.app).rect, [])
    table, _ = controls.table(reader.read(app.app), shot)
    data = {"table": "t1", "frame_seq": 1, "frame": [shot.width, shot.height], "elements": table}
    assert any('button "Say hello"' in line for line in parse_table(json.loads(json.dumps(data))).lines())


def test_a_dialog_comes_first_with_its_text(app, reader):
    user32.PostMessageW(app.hwnd, 0x0111, 14, 0)  # what its Delete button sends
    app.saw("dialog")
    time.sleep(0.5)
    r = reader.read(app.app)
    first = r.controls[0]
    assert first.layer == "dialog" and "cannot be undone" in first.dialog and "Delete everything?" in first.dialog
    assert not by_name(r, "Say hello").enabled, "the window behind a dialog cannot be used"


def test_the_picture_is_small_enough_for_the_engine(app):
    shot = capture.screen(windows.monitor_of(app.app).rect, [])
    assert max(shot.width, shot.height) <= 1536 and len(shot.jpeg) < 2_000_000


def test_our_own_windows_are_never_the_app_to_work_in():
    front = windows.front_app()
    assert front is None or front.pid != os.getpid()


def test_a_look_paints_over_passwords_of_other_windows_too(make_app):
    from agentico.desktop.real import RealDesktop

    worked_on, other = make_app("Worked on", 220, 160), make_app("Other", 220, 620)
    d = RealDesktop()
    look = d.look(worked_on.app, "screen", "background")
    im = picture(look.shot)
    (theirs,) = d.reader.passwords(other.hwnd)
    if windows.window_at((theirs[0] + theirs[2]) / 2, (theirs[1] + theirs[3]) / 2) != other.hwnd:
        pytest.skip("another window covers the test window")
    for rect in (look.reading.passwords[0], theirs):
        x0, y0, x1, y1 = (round(v) for v in look.shot.to_shot(rect))
        assert max(hi for _, hi in im.crop((x0 + 2, y0 + 2, x1 - 2, y1 - 2)).getextrema()) < 40
    assert look.front == "Python" and all(c.hwnd == worked_on.hwnd for c in look.reading.controls)


def test_a_look_at_one_app_holds_nothing_of_another(make_app):
    from agentico.desktop.real import RealDesktop

    app = make_app("Only me", 220, 160)
    d = RealDesktop()
    look = d.look(app.app, "app", "background")
    assert look.shot.region == windows.rect_of(app.hwnd)
    app.close()
    assert d.look(app.app, "app", "background") is None


def test_a_locked_screen_gives_no_picture_and_comes_back(monkeypatch):
    from mss.exception import ScreenShotError

    class Locked:
        def grab(self, _):
            raise ScreenShotError("BitBlt failed")

    region = windows.monitors()[0].rect
    monkeypatch.setattr(capture, "_screen", Locked())
    assert capture.screen(region, []).region == region, "a dead handle was not replaced"
    with monkeypatch.context() as m:
        m.setattr(capture.mss, "MSS", Locked)
        m.setattr(capture, "_screen", None)
        assert capture.screen(region, []) is None
    assert capture.screen(region, []).region == region


@pytest.mark.parametrize("idle, shown", [(5.0, ["front"]), (0.2, ["flash"])])
def test_an_opened_app_comes_forward_only_when_the_user_is_not_busy(app, monkeypatch, idle, shown):
    from agentico.desktop.real import RealDesktop

    did = []
    monkeypatch.setattr(windows, "idle_seconds", lambda: idle)
    monkeypatch.setattr(windows, "in_front", lambda a: False)
    monkeypatch.setattr(windows, "bring_to_front", lambda a: did.append("front") or True)
    monkeypatch.setattr(windows, "flash", lambda a: did.append("flash"))
    RealDesktop().reveal(app.app)
    assert did == shown
    assert windows.idle_seconds() == idle


def test_a_store_app_still_starting_is_not_taken_for_windows_own_frame(app, monkeypatch):
    """Its outer window belongs to ApplicationFrameHost; the app's own window
    appears inside it a moment later."""
    real = windows.class_name
    monkeypatch.setattr(windows, "class_name", lambda h: "ApplicationFrameWindow" if h == app.hwnd else real(h))
    assert windows.app_of(app.hwnd) is None


def test_in_background_a_covered_app_is_shown_to_the_model_alone(make_app):
    """Otherwise it works blind, behind the user's own window."""
    from agentico.desktop.real import RealDesktop

    under = make_app("Under", 300, 200)
    rect = windows.app_windows(under.app)[0].rect
    d = RealDesktop()
    monitor = windows.monitor_of(under.app).rect
    look = d.look(under.app, "screen", "background")
    assert look.shot.region == monitor and not look.alone
    make_app("Over", 300, 200)
    look = d.look(under.app, "screen", "background")
    assert look.shot.region == rect and look.alone
    assert any(c["title"] == "Say hello" for c in look.table)
    for mode in ("dry-run", "guide"):  # they talk about what the user sees
        assert not d.look(under.app, "screen", mode).alone


def test_no_picture_of_a_covered_app_falls_back_to_the_screen(make_app, monkeypatch):
    from agentico.desktop.real import RealDesktop

    under = make_app("Under", 300, 200)
    make_app("Over", 300, 200)
    monkeypatch.setattr(capture, "app_only", lambda app, masks: None)
    look = RealDesktop().look(under.app, "screen", "background")
    assert look.shot.region == windows.monitor_of(under.app).rect and not look.alone


def test_our_own_key_tap_is_not_the_user_being_busy(app, monkeypatch):
    from types import SimpleNamespace

    clock = {"now": 100_000, "last": 90_000}  # ten seconds ago
    tap = lambda *_: clock.update(last=clock["now"])  # noqa: E731
    monkeypatch.setattr(windows, "user32", SimpleNamespace(SendInput=tap, SetForegroundWindow=lambda h: 1))
    monkeypatch.setattr(windows, "kernel32", SimpleNamespace(GetTickCount=lambda: clock["now"]))
    monkeypatch.setattr(windows, "_last_input", lambda: clock["last"])
    monkeypatch.setattr(windows, "in_front", lambda a: False)
    monkeypatch.setattr(windows.time, "sleep", lambda s: clock.update(now=clock["now"] + 50))
    windows.to_front(app.hwnd, app.app)
    windows.to_front(app.hwnd, app.app)
    assert windows.idle_seconds() == 11.0
    clock["last"] = clock["now"] = clock["now"] + 500  # now the user moves the mouse
    assert windows.idle_seconds() == 0
