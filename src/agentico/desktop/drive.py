"""Drive mode: the real pointer and keyboard, in the window in front.

Input goes out through the engine's SendInput backend, so every event carries
the agent's tag and the watcher can tell it from the user's own.
"""

from __future__ import annotations

import time
from copy import deepcopy
from threading import Event

import comtypes
from freefall.act.events import HeldState, OSEvent, plan_events, release_all
from freefall.act.keys import MODIFIERS
from freefall.act.mapping import Mapping
from freefall.act.windows import TYPE_GAP_S, VK_NAMES, WindowsBackend
from freefall.commands import Command

from . import Refused
from .background import Background, is_under
from .controls import Control, Reader, Reading
from .win32 import user32
from .windows import App, in_front, pid_of, window_at


def _overlap(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


_MODIFIER_VKS = {"shift": 0x10, "ctrl": 0x11, "alt": 0x12, "win": 0x5B}


def user_modifiers() -> list[str]:
    """Modifier keys down right now. With a Ctrl the user holds, the letters
    the agent types would be shortcuts."""
    return [k for k, vk in _MODIFIER_VKS.items() if user32.GetAsyncKeyState(vk) & 0x8000]


class Drive:
    def __init__(self, reader: Reader, backend=None, modifiers=user_modifiers) -> None:
        self.reader = reader
        self.backend = backend or WindowsBackend()
        self.modifiers = modifiers
        self.state = HeldState()
        self.pointer: tuple[float, float] | None = None
        self.pressed_at: tuple[float, float] | None = None

    def held(self) -> list[str]:
        return [*self.state.keys, *([f"mouse:{self.state.button}"] if self.state.button else [])]

    def release(self) -> list[str]:
        """Let go of everything. A held mouse button goes back to where it was
        pressed first: a button acts where it is let go."""
        names = self.held()
        back, self.pressed_at = self.pressed_at if self.state.button else None, None
        for ev in release_all(self.state):
            if ev.kind == "mouse_up" and back is not None:
                self._post(OSEvent("mouse_drag", *back, button=ev.button))
                ev = OSEvent("mouse_up", *back, button=ev.button)
            try:
                self._post(ev)
            except OSError:
                pass  # e.g. a window running as administrator; keep letting go of the rest
        return names

    def run(
        self, cmd: Command, app: App, reading: Reading, control: Control | None, mapping: Mapping | None,
        stop: Event, *, visible_only: bool = True,
    ) -> str:  # fmt: skip
        self._wait_for_user_keys(stop)
        a = cmd.args
        if cmd.verb in ("el_press", "el_focus", "el_type"):
            return self._control(cmd, app, control, stop)
        if cmd.verb in ("click", "double", "drag") and mapping is not None:
            for x, y in ((a.get("x", a.get("x1")), a.get("y", a.get("y1"))),):
                gx, gy = mapping.to_global(x, y)
                if is_under((gx, gy, gx, gy), reading.passwords):
                    raise Refused("secure_field")
        if cmd.verb in ("type", "press", "hold"):
            if not in_front(app):
                raise Refused("app_not_in_front")
            if isinstance(self.reader.focused(app), tuple):
                raise Refused("secure_field")
        if cmd.verb == "press" and len(a["keys"]) == 1 and len(a["keys"][0]) == 1:
            # The key with this character differs between keyboards: on a
            # French one, the key "1" types "&". Type the character itself.
            self._events([OSEvent("unicode", text=a["keys"][0])], stop, app)
            return "hid-events"
        try:
            events = plan_events(cmd, mapping, deepcopy(self.state))
        except ValueError as exc:
            raise Refused("no_frame_mapping") from exc
        self._events(events, stop, app if cmd.verb in ("type", "press") else None)
        return "hid-events"

    def _control(self, cmd: Command, app: App, control: Control | None, stop: Event) -> str:
        c = self.reader.again(control) if control is not None else None
        if c is None:
            raise Refused("stale_target")
        if not c.enabled:
            raise Refused("element_disabled")
        x, y = c.center
        if cmd.verb == "el_press" and c.role not in ("field", "document", "combobox"):
            if cmd.args.get("ax_only"):
                return Background(self.reader).press(c)
            self._visible(app, x, y)
            self._click(x, y, stop)
            return "hid-events"
        if cmd.args.get("ax_only"):
            try:
                c.element.SetFocus()
            except comtypes.COMError as exc:
                raise Refused("ax_focus_failed") from exc
            time.sleep(0.05)
            if not in_front(app) or not c.element.CurrentHasKeyboardFocus:
                raise Refused("ax_focus_failed")
        else:
            self._visible(app, x, y)
            self._click(x, y, stop)
        if cmd.verb != "el_type":
            return "ax-focus"
        self._wait_for_focus(c, app)
        self._events([OSEvent("unicode", text=cmd.args["text"])], stop, app)
        return "hid-events"

    def _wait_for_focus(self, c: Control, app: App) -> None:
        """Typing before the field has the keyboard loses the text, or puts
        it somewhere else."""
        end = time.monotonic() + 1.0
        while time.monotonic() < end:
            now = self.reader.focused(app)
            if isinstance(now, tuple):
                raise Refused("secure_field")
            if in_front(app) and now is not None and _overlap(now.rect, c.rect):
                return
            time.sleep(0.02)
        raise Refused("focus_failed")

    def _visible(self, app: App, x: float, y: float) -> None:
        """Another window over the control would get the click."""
        top = window_at(x, y)
        if top is None or pid_of(top) != app.pid and not in_front(app):
            raise Refused("stale_target")

    def _click(self, x: float, y: float, stop: Event) -> None:
        self._events([OSEvent("mouse_move", x, y), OSEvent("mouse_down", x, y), OSEvent("mouse_up", x, y)], stop)

    def _wait_for_user_keys(self, stop: Event) -> None:
        """The user may still be letting go of the shortcut."""
        end = time.monotonic() + 1.5
        while held := [k for k in self.modifiers() if k not in self._our_modifiers()]:
            if stop.is_set():
                raise Refused("stopped")
            if time.monotonic() > end:
                raise Refused(f"user_holds_key: {held[0]}")
            time.sleep(0.02)

    def _our_modifiers(self) -> set[str]:
        names = {"control": "ctrl", "option": "alt", "cmd": "win", "shift": "shift"}
        return {names[k.removeprefix("right")] for k in self.state.keys if k in MODIFIERS}

    def _events(self, events: list[OSEvent], stop: Event, typing_in: App | None = None) -> None:
        """Post them one by one; a stop takes effect between two characters,
        and so does another window coming to the front while typing."""
        for i, ev in enumerate(events):
            if stop.is_set():
                raise Refused("stopped")
            if ev.kind == "sleep":
                if stop.wait(ev.ms / 1000):
                    raise Refused("stopped")
                continue
            if i and ev.kind == "mouse_down" and events[i - 1].kind == "mouse_move":
                time.sleep(0.015)  # let the app see the pointer arrive
            if ev.kind == "unicode":
                for ch in ev.text.replace("\r\n", "\n"):
                    if stop.is_set():
                        raise Refused("stopped")
                    if typing_in is not None and not in_front(typing_in):
                        raise Refused("app_not_in_front")
                    self._post(OSEvent("unicode", text=ch))
                    time.sleep(TYPE_GAP_S)
                continue
            self._post(ev)

    def _post(self, ev: OSEvent) -> None:
        if ev.kind in ("key_down", "key_up") and ev.key not in VK_NAMES:
            raise Refused("bad_command")
        try:
            self.backend.post(ev)
        except OSError as exc:
            raise Refused("app_refuses_input") from exc
        s = self.state
        if ev.kind == "key_down" and ev.key not in s.keys:
            s.keys.append(ev.key)
        elif ev.kind == "key_up" and ev.key in s.keys:
            s.keys.remove(ev.key)
        elif ev.kind == "mouse_down":
            s.button = ev.button
            self.pressed_at = (ev.x, ev.y) if ev.x is not None else self.pointer
        elif ev.kind == "mouse_up":
            s.button = self.pressed_at = None
        if ev.x is not None:
            self.pointer = (ev.x, ev.y)
