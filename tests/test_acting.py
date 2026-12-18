"""Acting. Background acts on the fixture app only; Drive posts to a recorder,
except one test that uses the real pointer on the fixture."""

import os
import time
from threading import Event

import pytest
from freefall.act.mapping import Mapping
from freefall.commands import parse_line

from agentico.desktop import Refused, capture, controls, launch, windows
from agentico.desktop.background import Background
from agentico.desktop.drive import Drive
from agentico.desktop.win32 import user32

TEXT = 'Écrire "ça" — œuf, مرحبا 👋'


@pytest.fixture(scope="module")
def reader():
    return controls.Reader()


class Desk:
    """One app, read once, and a way to run lines on it."""

    def __init__(self, fixture, reader, actor, whole_screen=False):
        self.f, self.reader, self.actor, self.whole = fixture, reader, actor, whole_screen
        self.stop = Event()
        self.look()

    def look(self):
        self.reading = self.reader.read(self.f.app)
        region = windows.monitor_of(self.f.app).rect if self.whole else windows.app_windows(self.f.app)[0].rect
        self.shot = capture.screen(region, [])
        self.table, self.refs = controls.table(self.reading, self.shot)
        self.mapping = Mapping(self.shot.width, self.shot.height, *self.shot.origin_size)

    def n(self, name, role=None):
        return next(n for n, c in self.refs.items() if c.name == name and role in (None, c.role))

    def xy(self, rect):
        x0, y0, x1, y1 = self.shot.to_shot(rect)
        return f"{round((x0 + x1) / 2)} {round((y0 + y1) / 2)}"

    def __call__(self, line, ax_only=False):
        elements = type("T", (), {"get": lambda _, n: self.table[n - 1], "table": "t"})()
        cmd = parse_line(line, width=self.shot.width, height=self.shot.height, elements=elements)
        assert getattr(cmd, "verb", None), cmd
        if ax_only:
            cmd.args["ax_only"] = True
        control = self.refs.get(cmd.args.get("el"))
        return self.actor.run(
            cmd, self.f.app, self.reading, control, self.mapping, self.stop, visible_only=self.whole
        )


def refused(code, call, *args):
    with pytest.raises(Refused) as e:
        call(*args)
    assert e.value.code == code


# ------------------------------------------------------------------ Background
@pytest.fixture
def back(app, reader):
    return Desk(app, reader, Background(reader))


@pytest.fixture
def user_window(alone, make_app):
    """Another app in front, with the keyboard in its field: the user at work."""
    other = make_app("User at work", 820, 160)
    windows.bring_to_front(other.app)
    if not windows.in_front(other.app):
        pytest.skip("Windows did not let the test window come to the front")
    return other


def test_types_exactly_and_presses_without_touching_the_users_window(user_window, make_app, reader):
    app = make_app("Worked on", 220, 160)
    d = Desk(app, reader, Background(reader))
    pointer = windows.pointer()
    n = len(user_window.lines)
    assert d(f'type #{d.n("Name", "field")} "{TEXT.replace(chr(34), chr(92) + chr(34))}"') == "pid-events"
    assert d(f"press #{d.n('Say hello')}") == "ax-press"
    assert app.saw("hello") == f"hello {TEXT!r}"
    assert windows.in_front(user_window.app), "the user's window lost its place"
    assert user_window.lines[n:] == [], "something reached the user's window"
    assert windows.pointer() == pointer


def test_typing_continues_where_it_was_and_return_reaches_the_field(app, back):
    back(f"press #{back.n('Name', 'field')}")
    back('type "one"')
    back('type " two"')
    back("press return")
    assert app.saw("return") == "return 'one two'"


def test_select_all_then_type_replaces(app, back):
    back(f'type #{back.n("Name", "field")} "old"')
    back("press ctrl+a")
    back('type "new"')
    back("press return")
    assert app.saw("return") == "return 'new'"


def test_click_by_position_presses_the_control_there(app, back):
    back(f'type #{back.n("Name", "field")} "pos"')
    back.look()
    back(f"click {back.xy(back.refs[back.n('Say hello')].rect)}")
    assert app.saw("hello") == "hello 'pos'"


def test_scroll_reaches_the_app(app, back):
    back("scroll 300 300 0 300")
    assert app.saw("wheel") == "wheel -360"


def test_scroll_distance_in_percent():
    from agentico.desktop.background import _percent

    assert _percent(0, 25, 600, 900) == 50  # 600 of 2400 pixels show: 1800 are hidden
    assert _percent(90, 25, 600, 900) == 100 and _percent(100, 25, 600, 900) == -1
    assert _percent(0, 25, 600, -50) == -1 and _percent(-1, 100, 600, 50) == -1


def test_a_password_field_is_refused(back):
    refused("secure_field", back, f"click {back.xy(back.reading.passwords[0])}")


def test_nothing_to_type_into_is_refused(back):
    refused("background_no_field", back, 'type "lost"')


def test_shortcuts_are_refused_in_background(back):
    refused("background_keys", back, "press ctrl+s")


def test_a_control_that_moved_is_stale(app, back):
    user32.SetWindowPos(app.hwnd, None, 260, 220, 0, 0, 0x1 | 0x4 | 0x10)
    time.sleep(0.2)
    refused("stale_target", back, f"press #{back.n('Say hello')}")


def test_a_closed_app_is_stale(app, back):
    app.close()
    refused("stale_target", back, f"press #{back.n('Say hello')}")


def test_a_point_outside_the_app_is_refused(app, reader):
    d = Desk(app, reader, Background(reader), whole_screen=True)
    left, top, *_ = windows.app_windows(app.app)[0].rect
    x, y = round((left - 60) * d.shot.width / d.mapping.width_pt), round((top + 60) * d.shot.height / d.mapping.height_pt)
    refused("off_target_window", d, f"click {x} {y}")


def test_a_covered_point_is_refused_when_the_model_sees_the_whole_screen(alone, app, make_app, reader):
    d = Desk(app, reader, Background(reader), whole_screen=True)
    spot = d.xy(d.refs[d.n("Say hello")].rect)
    cover = make_app("Cover", 220, 160)
    windows.bring_to_front(cover.app)
    time.sleep(0.2)
    refused("off_target_window", d, f"click {spot}")


def test_a_button_that_opens_a_dialog_does_not_hang(app, back):
    t = time.monotonic()
    back(f"press #{back.n('Delete everything')}")
    app.saw("dialog")
    assert time.monotonic() - t < 5
    time.sleep(0.4)
    back.look()
    cancel = next(n for n, c in back.refs.items() if c.layer == "dialog" and c.role == "button" and c.id == "2")
    back(f"press #{cancel}")
    assert app.saw("kept")


# ----------------------------------------------------------------------- Drive
class Recorder:
    def __init__(self, on_post=None):
        self.events, self.on_post = [], on_post

    def post(self, ev):
        self.events.append(ev)
        if self.on_post:
            self.on_post(self)

    @property
    def text(self):
        return "".join(e.text for e in self.events if e.kind == "unicode")


@pytest.fixture
def front(app, reader, monkeypatch):
    import agentico.desktop.drive as drive

    monkeypatch.setattr(drive, "in_front", lambda a: True)
    rec = Recorder()
    return Desk(app, reader, Drive(reader, rec, modifiers=list)), rec


def test_drive_types_one_character_at_a_time_and_stops_at_once(front):
    d, rec = front
    d('type "abc"')
    assert rec.text == "abc"
    rec.on_post = lambda r: d.stop.set() if r.text.endswith("XY") else None
    refused("stopped", d, 'type "XYZ"')
    assert rec.text == "abcXY"


def test_drive_waits_for_the_users_keys_then_refuses(app, reader, monkeypatch):
    import agentico.desktop.drive as drive

    monkeypatch.setattr(drive, "in_front", lambda a: True)
    rec = Recorder()
    refused("user_holds_key: ctrl", Desk(app, reader, Drive(reader, rec, modifiers=lambda: ["ctrl"])), 'type "a"')
    assert rec.events == []


def test_drive_lets_go_where_the_button_went_down(front):
    d, rec = front
    d("move 100 100")
    d("hold mouse")
    d("move 200 150")
    d("hold shift")
    assert d.actor.held() == ["shift", "mouse:left"]
    start = next(e for e in rec.events if e.kind == "mouse_move")
    assert d.actor.release() == ["shift", "mouse:left"]
    up = next(e for e in rec.events if e.kind == "mouse_up")
    assert (up.x, up.y) == (start.x, start.y)
    assert any(e.kind == "key_up" and e.key == "shift" for e in rec.events) and d.actor.held() == []


def test_drive_types_digits_as_characters(front):
    """On a French keyboard the key 1 types "&"."""
    d, rec = front
    d("press 1")
    assert [(e.kind, e.text) for e in rec.events] == [("unicode", "1")]


def test_drive_never_types_into_an_app_that_is_not_in_front(app, user_window, reader):
    rec = Recorder()
    refused("app_not_in_front", Desk(app, reader, Drive(reader, rec, modifiers=list)), 'type "a"')
    assert rec.events == []


@pytest.mark.skipif(not os.environ.get("AGENTICO_REAL_INPUT"), reason="set AGENTICO_REAL_INPUT=1 to run it")
def test_drive_for_real_on_the_test_window(alone, app, reader):
    """The real pointer and keys, only while the test window has them."""
    if not windows.bring_to_front(app.app):
        pytest.skip("Windows did not let the test window come to the front")
    before = windows.pointer()
    d = Desk(app, reader, Drive(reader, modifiers=list), whole_screen=True)
    try:
        d(f'type #{d.n("Name", "field")} "Été 12€ سلام 👋"')
        d(f"click {d.xy(d.refs[d.n('Say hello')].rect)}")
        assert app.saw("hello") == "hello 'Été 12€ سلام 👋'"
    finally:
        user32.SetCursorPos(*before)


# ------------------------------------------------------------------------ open
APPS = [
    ("Bloc-notes", "Microsoft.WindowsNotepad_8wekyb3d8bbwe!App"),
    ("Calculatrice", "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"),
    ("Google Chrome", "Chrome"),
    ("Word", "Microsoft.Office.WINWORD.EXE.15"),
    ("WordPad Help", "{1AC14E77}\\wphelp.chm"),
    ("Paramètres", "windows.immersivecontrolpanel_cw5n1h2txyewy!microsoft.windows.immersivecontrolpanel"),
    ("Uninstall Word Tools", "C:\\x\\unins000.exe"),
]


@pytest.mark.parametrize(
    "said, name",
    [
        ("Notepad", "Bloc-notes"), ("bloc-notes", "Bloc-notes"), ("Chrome", "Google Chrome"), ("word", "Word"),
        ("calculator", "Calculatrice"), ("Parametres", "Paramètres"), ("settings", "Paramètres"),
    ],
)  # fmt: skip
def test_finds_an_app_by_the_name_people_use(said, name):
    assert launch.pick(said, APPS)[0] == name


@pytest.mark.parametrize("said", ["Photoshop", "C:\\evil.bat", "cmd /c del x", "", "..\\x.ps1", "a"])
def test_anything_else_is_not_found(said):
    assert launch.pick(said, APPS) is None


def test_open_refuses_what_is_not_an_app_folder_or_link():
    for said in ("C:\\Windows\\System32\\cmd.exe", "file:///C:/x.bat", "cmd /c del x"):
        with pytest.raises(Refused, match="open_scheme_refused|open_not_found"):
            launch.open_target(said, False)


def test_this_pc_lists_its_apps():
    apps = launch.installed_apps()
    assert len(apps) > 10 and launch.pick("settings", apps) and launch.pick("file explorer", apps)


def test_open_switches_to_an_app_that_is_running(make_app, monkeypatch):
    app = make_app("Agentico switch test")
    monkeypatch.setattr(launch, "installed_apps", lambda: [])
    got = launch.open_target("agentico switch test", front=False)
    assert (got.kind, got.app) == ("app", app.app)


# ---------------------------------------------------------------------- calculators
class Calculator:
    """A reader that finds a calculator's buttons and no text field."""

    WINDOWS = {**{str(d): f"num{d}Button" for d in range(10)}, "+": "plusButton", "-": "minusButton", "*": "multiplyButton",
               "/": "divideButton", "=": "equalButton", ",": "decimalSeparatorButton"}  # fmt: skip

    def __init__(self, by_id=True, leave_out=""):
        self.controls = [
            controls.Control("button", "in any language" if by_id else key, (0, 0, 9, 9), id=id_ if by_id else "")
            for key, id_ in self.WINDOWS.items()
            if key not in leave_out
        ]

    def read(self, app):
        return controls.Reading(self.controls, [])

    def focused(self, app):
        return None

    def again(self, c):
        return c


def calculator(monkeypatch, **options):
    b, pressed = Background(Calculator(**options)), []
    monkeypatch.setattr(b, "press", lambda c: pressed.append(c.id or c.name) or "ax-press")

    def run(line, stop=None):
        cmd = parse_line(line, width=100, height=100)
        return b.run(cmd, windows.front_app(), controls.Reading([], []), None, None, stop or Event())

    return run, pressed


def test_typing_into_a_calculator_presses_its_keys_in_order(monkeypatch):
    run, pressed = calculator(monkeypatch)
    run('type "64 * 3.7"')
    run("press return")
    assert pressed == ["num6Button", "num4Button", "multiplyButton", "num3Button", "decimalSeparatorButton", "num7Button", "equalButton"]  # fmt: skip


def test_a_calculator_whose_keys_only_have_names(monkeypatch):
    run, pressed = calculator(monkeypatch, by_id=False)
    run('type "12×8="')
    assert pressed == ["1", "2", "*", "8", "="]


def test_text_a_calculator_has_no_key_for_presses_nothing(monkeypatch):
    run, pressed = calculator(monkeypatch)
    with pytest.raises(Refused, match="background_no_field"):
        run('type "12 apples"')
    assert pressed == []


@pytest.mark.parametrize("missing", ["=", "7"])
def test_other_buttons_with_digits_are_not_a_calculator(monkeypatch, missing):
    """Page numbers, or the keypad of a bank that asks for a code."""
    run, pressed = calculator(monkeypatch, by_id=False, leave_out=missing)
    with pytest.raises(Refused, match="background_no_field"):
        run('type "12"')
    assert pressed == []


def test_stop_in_the_middle_of_a_sum(monkeypatch):
    stop = Event()
    run, pressed = calculator(monkeypatch)
    stop.set()
    with pytest.raises(Refused, match="stopped"):
        run('type "12"', stop)
    assert pressed == []


def test_a_field_that_takes_the_typing_wins_over_the_keys(monkeypatch):
    fake = Calculator()
    b = Background(fake)
    assert "=" in b.calculator(None)
    fake.focused = lambda app: controls.Control("field", "Notes", (0, 0, 9, 9))
    assert b.calculator(None) == {}
    fake.focused = lambda app: (0, 0, 9, 9)  # a password
    assert b.calculator(None) == {}


# ---------------------------------------------------------------------- web pages
def test_a_page_in_a_browser_that_is_open_already(app, monkeypatch):
    """No new window appears: the browser is the app to work in, even when
    it was minimised and Windows did not bring it forward."""
    user32.ShowWindow(app.hwnd, 7)  # minimised, the user's window stays in front
    monkeypatch.setattr(launch, "_browser", lambda link: app.app.exe)
    monkeypatch.setattr(launch, "_shell32", type("S", (), {"ShellExecuteW": lambda *a: 42})())
    monkeypatch.setattr(launch, "_windows_of", lambda exe: [app.hwnd])  # not the Python that runs the tests
    got = launch.open_target("https://example.com", front=False)
    assert (got.kind, got.app) == ("url", app.app)
    assert not user32.IsIconic(app.hwnd) and not windows.in_front(app.app)


def test_this_pc_has_a_browser_for_links():
    assert launch._browser("https://example.com").lower().endswith(".exe")


def test_enter_after_the_text_is_pressed_or_nothing_is_typed(monkeypatch):
    """`type "cats\\n"` in a search box: a line break in it would do nothing."""
    from agentico.desktop import background

    did = []
    b = Background(None)
    b.field = controls.Control("combobox", "Search", (0, 0, 9, 9), hwnd=1)
    monkeypatch.setattr(background, "_edit_window", lambda c: 0)
    monkeypatch.setattr(b, "_set_value", lambda text: did.append(text) or "ax-value")
    monkeypatch.setattr(b, "_keys", lambda keys, app: did.append(keys) or "pid-events")
    monkeypatch.setattr(background, "in_front", lambda app: True)
    b._type("cats\n", None, Event())
    assert did == ["cats", ["return"]]
    did.clear()
    monkeypatch.setattr(background, "in_front", lambda app: False)
    with pytest.raises(Refused, match="background_keys"):
        b._type("cats\n", None, Event())
    assert did == []
