"""What Agentico sees: windows, pictures, controls. Acts on nothing."""

import io
import json
import os
import time
from threading import Event
from types import SimpleNamespace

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


def on_top(fixture, of=None):
    """Above the user's windows too, without taking the keyboard from them."""
    keep = 0x1 | 0x2 | 0x10  # no size, move or focus
    windows.user32.SetWindowPos(fixture.hwnd, -1, 0, 0, 0, 0, keep)
    if of:  # Windows may put a new topmost window below the one already there
        windows.user32.SetWindowPos(of.hwnd, fixture.hwnd, 0, 0, 0, 0, keep)
    time.sleep(0.1)


def test_in_background_a_covered_app_is_shown_to_the_model_alone(make_app):
    """Otherwise it works blind, behind the user's own window."""
    from agentico.desktop.real import RealDesktop

    under = make_app("Under", 300, 200)
    on_top(under)
    rect = windows.app_windows(under.app)[0].rect
    if windows.covered(under.app):
        pytest.skip("the PC is locked")
    d = RealDesktop()
    monitor = windows.monitor_of(under.app).rect
    look = d.look(under.app, "screen", "background")
    assert look.shot.region == monitor and not look.alone
    on_top(make_app("Over", 300, 200), of=under)
    look = d.look(under.app, "screen", "background")
    assert look.shot.region == rect and look.alone
    assert any(c["title"] == "Say hello" for c in look.table)
    for mode in ("dry-run", "guide"):  # they talk about what the user sees
        assert not d.look(under.app, "screen", mode).alone


def test_no_picture_of_a_covered_app_falls_back_to_the_screen(make_app, monkeypatch):
    from agentico.desktop.real import RealDesktop

    under = make_app("Under", 300, 200)
    on_top(under)
    over = make_app("Over", 300, 200)
    on_top(over, of=under)
    if not windows.covered(under.app) or windows.covered(over.app):
        pytest.skip("the PC is locked")
    monkeypatch.setattr(capture, "app_only", lambda app, masks: None)
    look = RealDesktop().look(under.app, "screen", "background")
    assert look.shot.region == windows.monitor_of(under.app).rect and not look.alone


def test_our_own_key_tap_is_not_the_user_being_busy(app, monkeypatch):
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


def test_a_search_box_is_reported_as_one(app, reader):
    """Enter there only searches, so the engine need not ask about it."""
    box = controls.Control("combobox", "Rechercher", (300, 250, 400, 270), search=True)
    shot = capture.screen(windows.monitor_of(app.app).rect, [])
    rows, _ = controls.table(controls.Reading([box], []), shot)
    assert rows[0]["role"] == "AXSearchField"
    assert not any(c.search for c in reader.read(app.app).controls)


@pytest.mark.parametrize(
    "busy, came_forward", [(5.0, None), (0.2, False)], ids=["the user waits", "the user is typing"]
)
def test_an_app_opens_in_front_only_when_the_user_is_not_busy(monkeypatch, busy, came_forward):
    """A covered browser stops drawing its pages, and you want to see it work."""
    from agentico.desktop import launch
    from agentico.desktop.real import RealDesktop

    asked = []
    monkeypatch.setattr(windows, "idle_seconds", lambda: busy)
    monkeypatch.setattr(launch, "open_target", lambda name, front: asked.append(front) or launch.Opened("app", None, name))
    d = RealDesktop()
    d.open("Mail", False)
    d.open("Mail", True)
    assert asked == [came_forward, True]


def test_a_page_opened_behind_comes_forward_when_the_user_pauses(app, monkeypatch):
    """A browser that was never uncovered shows and lists nothing of the page."""
    from agentico.desktop import launch
    from agentico.desktop.real import RealDesktop

    d, idle, front = RealDesktop(), [0.1, 0.3, 0.6, 2.0], []
    monkeypatch.setattr(launch, "open_target", lambda name, front: launch.Opened("url", app.app, name))
    monkeypatch.setattr(windows, "idle_seconds", lambda: idle.pop(0) if len(idle) > 1 else idle[0])
    monkeypatch.setattr(windows, "in_front", lambda a: bool(front))
    monkeypatch.setattr(windows, "bring_to_front", lambda a: front.append(len(idle)) or True)
    monkeypatch.setattr(d.reader, "pages", lambda a: [("https://example.com/", (0, 0, 5000, 5000))] if front else [])
    d.open("https://example.com", False)
    assert front == [1], "once, at the first pause"


def test_opening_a_page_waits_until_it_is_there(app, monkeypatch):
    """YouTube's empty frame stands still for two seconds before any video."""
    from agentico.desktop import launch
    from agentico.desktop.real import RealDesktop

    d = RealDesktop()
    monkeypatch.setattr(launch, "open_target", lambda name, front: launch.Opened("url", app.app, name))
    toolbar = [controls.Control("button", "Back", (0, 0, 9, 9))] * 40
    document = controls.Control("document", "YouTube", (0, 100, 900, 900))
    video = controls.Control("link", "Battlefield", (100, 200, 300, 250))
    videos = [0, 0, 0, 0, 2, 30, 30, 30, 30, 30]
    pages = [[], [("https://other.example/", (0, 100, 900, 900))]]

    def read(_app):
        return controls.Reading([*toolbar, document, *[video] * videos.pop(0)], [])

    monkeypatch.setattr(d.reader, "read", read)
    monkeypatch.setattr(d.reader, "pages", lambda a: pages.pop(0) if pages else [("https://www.example.com/x", (0, 100, 900, 900))])
    d.open("https://example.com", False)
    assert videos == [30, 30], "three equal readings with videos in them"


@pytest.mark.parametrize("leads_on, line", [
    (True, "press #1"), (True, "click 400 240 left"), (False, "press #2"), (False, "click 400 400 left"),
])  # fmt: skip
def test_after_a_link_the_next_page_is_awaited(app, monkeypatch, leads_on, line):
    """The picture taken half a second later still showed the old page, and
    the model pressed the same link again."""
    from freefall.commands import parse_line

    from agentico.desktop.real import RealDesktop

    d, waited = RealDesktop(), []
    win = windows.app_windows(app.app)[0]
    left, top = win.rect[:2]
    link = controls.Control("link", "Video", (left + 20, top + 40, left + 300, top + 90), hwnd=win.hwnd)
    button = controls.Control("button", "Menu", (left + 20, top + 200, left + 300, top + 250), hwnd=win.hwnd)
    reading = controls.Reading([link, button], [])
    look = SimpleNamespace(reading=reading)
    mapping = SimpleNamespace(to_global=lambda x, y: (left + 50, top + (60 if y == 240 else 220)))
    asked = iter([["https://a.example/list"]] * 4 + [["https://a.example/video"]] * 99)
    monkeypatch.setattr(d.reader, "pages", lambda a: [(x, (0, 0, 9, 9)) for x in next(asked)])
    monkeypatch.setattr(d, "_wait_for_page", lambda a, address, stop: waited.append(address))
    monkeypatch.setattr(d.background, "run", lambda *a, **k: "ax-press")
    table = SimpleNamespace(table="t1", get=lambda n: {"n": n})
    cmd = parse_line(line, width=1000, height=1000, elements=table)
    control = {"press #1": link, "press #2": button}.get(line)
    d.act("background", cmd, app.app, look, control, mapping, Event(), False)
    assert waited == (["https://a.example/video"] if leads_on else [])


@pytest.mark.parametrize("failures, controls_found", [(2, True), (99, False)])
def test_a_page_that_changes_while_it_is_read_is_read_again(app, monkeypatch, failures, controls_found):
    import comtypes

    r = controls.Reader()
    real, left = r._window, [failures]

    def sometimes(*args):
        if left[0] > 0:
            left[0] -= 1
            raise comtypes.COMError(-2147220991, "not available", None)
        return real(*args)

    monkeypatch.setattr(r, "_window", sometimes)
    got = r.read(app.app)
    assert bool(got.controls) is controls_found and got.failed is not controls_found


def test_a_failed_reading_keeps_the_password_boxes_covered(app, monkeypatch):
    from agentico.desktop.real import RealDesktop

    d = RealDesktop()
    first = d.look(app.app, "app", "background")
    assert first.reading.passwords
    d._acted = True
    monkeypatch.setattr(d.reader, "read", lambda a: controls.Reading([], [], failed=True))
    again = d.look(app.app, "app", "background")
    assert again.reading.passwords == first.reading.passwords
    (box,) = again.reading.passwords
    x0, y0, x1, y1 = (round(v) for v in again.shot.to_shot(box))
    assert len(picture(again.shot).crop((x0 + 4, y0 + 4, x1 - 4, y1 - 4)).getcolors(64) or [0] * 99) < 8, "painted over"
