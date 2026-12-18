"""The shortcut, Esc twice and the user taking over. The only key really
posted here is 0xE8, which Windows leaves unassigned: no app reacts to it."""

import ctypes
import time

import pytest
from freefall._win32 import OUR_TAG
from freefall.act.windows import INPUT, _key_input

from agentico.desktop.monitor import Monitor, Takeover, parse_shortcut
from agentico.desktop.win32 import user32


def test_esc_twice_within_a_second_stops():
    t = Takeover()
    assert t.key(0.0, 0x1B, True) == "input"
    t.key(0.05, 0x1B, False)
    assert t.key(0.5, 0x1B, True) == "escape"


def test_esc_held_down_or_slow_does_not():
    t = Takeover()
    t.key(0.0, 0x1B, True)
    assert t.key(0.5, 0x1B, True) is None  # repeating while held
    t.key(0.6, 0x1B, False)
    assert t.key(1.4, 0x1B, True) == "input"


def test_a_bumped_desk_is_not_a_takeover():
    t = Takeover()
    assert [t.mouse(x, True, False) for x in (0.0, 0.3, 0.6)] == [None, None, None]
    assert [t.mouse(x, True, False) for x in (2.0, 2.01, 2.02)] == [None, None, "input"]
    assert t.mouse(3.0, False, True) == "input"


@pytest.mark.parametrize("text, want", [("ctrl+shift+space", (6, 0x20)), ("F9", (0, 0x78)), ("Ctrl + Alt+Shift + a", (7, 0x41))])
def test_shortcuts(text, want):
    assert parse_shortcut(text) == want


@pytest.mark.parametrize("text", ["space", "ctrl+alt+a", "shift+a", "ctrl+%", "a+b", "", "ctrl+"])
def test_shortcuts_that_would_get_in_the_way(text):
    with pytest.raises(ValueError):
        parse_shortcut(text)


def post(tag):
    pair = (INPUT * 2)(_key_input(vk=0xE8), _key_input(vk=0xE8, flags=2))
    for i in pair:
        i.ki.dwExtraInfo = tag
    user32.SendInput(2, pair, ctypes.sizeof(INPUT))
    time.sleep(0.15)


def test_the_agents_own_input_is_ignored_and_other_input_is_seen():
    seen = []
    m = Monitor(seen.append, lambda *_: None)
    try:
        post(0)
        assert seen == [], "watching while idle"
        assert m.watch(True)
        # The user may be using this PC: count only around our own key.
        m.on_event = lambda what: None
        ours, others = [], []
        real = m._decide.key

        def spy(t, vk, down):
            (others if vk == 0xE8 else ours).append(vk)
            return real(t, vk, down)

        m._decide.key = spy
        post(OUR_TAG)
        assert others == []
        post(0)
        assert others == [0xE8, 0xE8]
        assert m.watch(False)
        post(0)
        assert others == [0xE8, 0xE8]
    finally:
        m.close()


def test_a_shortcut_another_program_has_is_reported():
    a, b = Monitor(lambda _: None, lambda *_: None), Monitor(lambda _: None, lambda *_: None)
    try:
        assert a.set_shortcut("ctrl+alt+shift+f23")
        assert not b.set_shortcut("ctrl+alt+shift+f23")
        assert a.set_shortcut("ctrl+alt+shift+f22") and b.set_shortcut("ctrl+alt+shift+f23")
    finally:
        a.close()
        b.close()


def test_holding_the_talk_key_is_seen_from_press_to_release():
    """F23 is on no keyboard here, and Windows hands a shortcut to its owner only."""
    seen = []
    m = Monitor(lambda _: None, lambda down, seconds: seen.append((down, seconds)))
    try:
        assert m.set_shortcut("f23")
        for flags, wait in ((0, 0.4), (2, 0.2)):
            key = (INPUT * 1)(_key_input(vk=0x86, flags=flags))
            user32.SendInput(1, key, ctypes.sizeof(INPUT))
            time.sleep(wait)
        assert [down for down, _ in seen] == [True, False]
        assert 0.3 < seen[1][1] < 0.6
    finally:
        m.close()
