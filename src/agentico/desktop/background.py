"""Background mode: acts inside one app's windows while the user keeps their
own pointer, keyboard and window in front.

Controls are worked through UI Automation; what has no such control gets
window messages. Nothing here moves the pointer, presses a real key or brings
a window forward. Where an app gives no way to do that, the line is refused
and the model is told.
"""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes as w
from threading import Event

import comtypes
from freefall.act.keys import MODIFIERS
from freefall.act.mapping import Mapping
from freefall.act.windows import EXTENDED_VKS, VK_NAMES
from freefall.commands import Command

from . import Refused
from .controls import Control, Reader, Reading, U, at
from .win32 import class_name, user32
from .windows import App, app_of, app_window_at, app_windows, in_front, to_front, window_at

_TIMEOUT = -2147220987  # UIA_E_TIMEOUT: the press arrived, the app is busy with it (a dialog it opened)
_WM_CHAR, _WM_KEYDOWN, _WM_KEYUP = 0x102, 0x100, 0x101
_BUTTONS = {"left": (0x201, 0x202, 0x203, 1), "right": (0x204, 0x205, 0x206, 2), "middle": (0x207, 0x208, 0x209, 16)}
_EDIT = ("edit", "richedit", "scintilla", "tmemo", "tedit")
FIELDS = ("field", "document")
# The keys of Windows' own calculator, whose names change with the language.
_CALCULATOR_IDS = {f"num{d}Button": str(d) for d in range(10)} | {
    "plusButton": "+", "minusButton": "-", "multiplyButton": "*", "divideButton": "/", "equalButton": "=",
    "decimalSeparatorButton": ".", "percentButton": "%", "openParenthesisButton": "(", "closeParenthesisButton": ")",
}  # fmt: skip
_SAME_KEY = {"×": "*", "x": "*", "X": "*", "÷": "/", ":": "/", "−": "-", "–": "-", ",": "."}
_CALCULATOR = {*_CALCULATOR_IDS.values()}
# Browsers, Electron apps, Firefox, Store and WinUI apps
_OWN_FOCUS = ("Chrome_WidgetWin", "Mozilla", "ApplicationFrame", "Windows.UI.Core", "WinUI")


def is_under(rect, rects) -> bool:
    x, y = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
    return any(r[0] <= x < r[2] and r[1] <= y < r[3] for r in rects)


class Background:
    def __init__(self, reader: Reader) -> None:
        self.reader = reader
        self.field: Control | None = None  # where typing goes: the user's own focus is never moved
        self.all_selected = False

    def held(self) -> list[str]:
        return []

    def release(self) -> list[str]:
        self.field, self.all_selected = None, False
        return []

    def run(
        self, cmd: Command, app: App, reading: Reading, control: Control | None, mapping: Mapping | None,
        stop: Event, *, visible_only: bool = True,
    ) -> str:  # fmt: skip
        """Do one line. Returns how it was done; raises Refused.
        `visible_only`: the model saw the whole screen, so a point counts
        only where this app is what the user sees there."""
        users = user32.GetForegroundWindow()
        if users and not in_front(app):
            try:
                return self._run(cmd, app, reading, control, mapping, stop, visible_only)
            finally:
                _give_back(users, app)
        return self._run(cmd, app, reading, control, mapping, stop, visible_only)

    def _run(self, cmd, app, reading, control, mapping, stop, visible_only) -> str:
        a = cmd.args
        match cmd.verb:
            case "el_press" | "el_focus" | "el_type":
                c = self._current(control)
                if cmd.verb == "el_type":
                    self._focus(c)
                    return self._type(a["text"], app, stop)
                return self._focus(c) if cmd.verb == "el_focus" else self.press(c)
            case "click" | "double":
                return self._click(cmd, app, reading, mapping, visible_only)
            case "type":
                if keys := self.calculator(app):
                    return self._calculate(a["text"], keys, stop)
                self._find_field(app)
                return self._type(a["text"], app, stop)
            case "press":
                if a["keys"] == ["return"] and (keys := self.calculator(app)):
                    return self._calculate("=", keys, stop)
                return self._keys(a["keys"], app)
            case "scroll":
                return self._scroll(a, app, mapping, visible_only)
            case "move":
                return "noop"
            case _:  # drag, hold, release: these need the real pointer or keyboard
                raise Refused("background_keys")

    # ------------------------------------------------------------------ controls
    def _current(self, control: Control | None) -> Control:
        now = self.reader.again(control) if control is not None else None
        if now is None:
            raise Refused("stale_target")
        if not now.enabled:
            raise Refused("element_disabled")
        return now

    def _focus(self, c: Control) -> str:
        """Typing goes to this control from now on. Only we remember it: real
        focus would bring the window to the front, unless it is there already."""
        self.field, self.all_selected = c, False
        hwnd = _edit_window(c)
        if hwnd:
            _send(hwnd, 0xB1, 0x7FFFFFFF, 0x7FFFFFFF)  # EM_SETSEL: after what is there
        elif c.hwnd and user32.GetForegroundWindow() == c.hwnd:
            try:
                c.element.SetFocus()  # so that keys such as Enter reach it
            except comtypes.COMError:
                pass
        return "ax-focus"

    def press(self, c: Control) -> str:
        if c.role in FIELDS:
            return self._focus(c)
        if _press_classic_button(c):
            return "ax-press"
        e = c.element
        for pattern, interface, act in (
            (U.UIA_InvokePatternId, U.IUIAutomationInvokePattern, "Invoke"),
            (U.UIA_TogglePatternId, U.IUIAutomationTogglePattern, "Toggle"),
            (U.UIA_SelectionItemPatternId, U.IUIAutomationSelectionItemPattern, "Select"),
            (U.UIA_ExpandCollapsePatternId, U.IUIAutomationExpandCollapsePattern, None),
            (U.UIA_LegacyIAccessiblePatternId, U.IUIAutomationLegacyIAccessiblePattern, "DoDefaultAction"),
        ):
            p = _pattern(e, pattern, interface)
            if p is None:
                continue
            try:
                if act is None:
                    p.Collapse() if p.CurrentExpandCollapseState == 1 else p.Expand()
                elif act == "DoDefaultAction" and not p.CurrentDefaultAction:
                    continue
                else:
                    getattr(p, act)()
                return "ax-press"
            except comtypes.COMError as exc:
                if exc.hresult == _TIMEOUT:
                    return "ax-press"
        x, y = c.center
        return self._post_click(c.hwnd, x, y, "left", 1)

    # ------------------------------------------------------------------ pointer
    def _window(self, app: App, x: float, y: float, visible_only: bool):
        win = app_window_at(app, x, y)
        if win is None or (visible_only and window_at(x, y) != win.hwnd):
            raise Refused("off_target_window")
        return win

    def _click(self, cmd: Command, app: App, reading: Reading, mapping: Mapping | None, visible_only: bool) -> str:
        a = cmd.args
        if mapping is None:
            raise Refused("no_frame_mapping")
        x, y = mapping.to_global(a["x"], a["y"])
        win = self._window(app, x, y, visible_only)
        if is_under((x, y, x, y), reading.passwords):
            raise Refused("secure_field")
        button, count = a.get("button", "left"), 2 if cmd.verb == "double" else a.get("count", 1)
        c = at(reading, win.hwnd, x, y)
        if c is not None and button == "left" and count == 1 and c.role != "cell":
            return self.press(self._current(c))
        return self._post_click(win.hwnd, x, y, button, count)

    def _post_click(self, hwnd: int, x: float, y: float, button: str, count: int) -> str:
        down, up, double, held = _BUTTONS[button]
        child, pos = _deepest(hwnd, x, y)
        user32.PostMessageW(child, 0x200, 0, pos)  # WM_MOUSEMOVE: some apps look at where it was last
        for n in range(count):
            if not user32.PostMessageW(child, double if n == 1 else down, held, pos):
                raise Refused("background_focus")  # an app running as administrator takes no messages from us
            user32.PostMessageW(child, up, 0, pos)
        return "pid-events"

    def _scroll(self, a: dict, app: App, mapping: Mapping | None, visible_only: bool) -> str:
        if mapping is None:
            raise Refused("no_frame_mapping")
        x, y = mapping.to_global(a["x"], a["y"])
        win = self._window(app, x, y, visible_only)
        dx, dy = mapping.scale_delta(a["dx"], a["dy"])
        if self._scroll_pane(win.hwnd, x, y, dx, dy):
            return "ax-press"
        child, _ = _deepest(win.hwnd, x, y)
        where = _point(round(x), round(y))  # wheel messages carry screen positions
        for amount, message in ((-dy, 0x20A), (dx, 0x20E)):
            if amount:
                # 100 pixels is about one notch of a wheel.
                notches = max(1, round(abs(amount) / 100)) * (1 if amount > 0 else -1)
                if not user32.PostMessageW(child, message, (notches * 120 & 0xFFFF) << 16, where):
                    raise Refused("background_focus")
        return "pid-events"

    def _scroll_pane(self, hwnd: int, x: float, y: float, dx: float, dy: float) -> bool:
        """Scroll the innermost pane at the point that can move that way."""
        panes = []
        try:
            for e, r in self.reader.scrollable(hwnd):
                if r[0] <= x < r[2] and r[1] <= y < r[3]:
                    panes.append(((r[2] - r[0]) * (r[3] - r[1]), e, r))
        except (comtypes.COMError, OSError):
            return False
        for _, e, r in sorted(panes, key=lambda p: p[0]):
            p = _pattern(e, U.UIA_ScrollPatternId, U.IUIAutomationScrollPattern)
            if p is None:
                continue
            try:
                to_x = _percent(p.CurrentHorizontalScrollPercent, p.CurrentHorizontalViewSize, r[2] - r[0], dx)
                to_y = _percent(p.CurrentVerticalScrollPercent, p.CurrentVerticalViewSize, r[3] - r[1], dy)
                if to_x == to_y == -1:
                    continue  # at its end already: the pane around it moves, as with a wheel
                p.SetScrollPercent(to_x, to_y)
                return True
            except comtypes.COMError:
                continue
        return False

    # ------------------------------------------------------------------ keyboard
    def _find_field(self, app: App) -> None:
        if self.field is not None:
            if self.reader.again(self.field) is None and not _alive(self.field):
                self.field = None
                raise Refused("background_focus")
            return
        c = self.reader.focused(app)  # the user's own cursor, when this app is in front
        if isinstance(c, tuple):
            raise Refused("secure_field")
        if c is None or c.role not in (*FIELDS, "combobox"):
            raise Refused("background_no_field")
        self.field, self.all_selected = c, False

    def calculator(self, app: App, reading: Reading | None = None) -> dict[str, Control]:
        """The keys of a calculator, which has those instead of a text field.
        Only with all ten digits and "=", so page numbers or the keypad of a
        bank never count. Empty while a field has the typing."""
        if self.field is not None:
            return {}
        c = self.reader.focused(app)
        if isinstance(c, tuple) or c is not None and c.role in (*FIELDS, "combobox"):
            return {}
        keys: dict[str, Control] = {}
        for c in (reading or self.reader.read(app)).controls:
            key = _CALCULATOR_IDS.get(c.id) or _SAME_KEY.get(c.name, c.name)
            if c.role == "button" and c.enabled and key in _CALCULATOR:
                keys.setdefault(key, c)
        return keys if {*"0123456789="} <= keys.keys() else {}

    def _calculate(self, text: str, keys: dict[str, Control], stop: Event) -> str:
        """Models are good at writing a sum and bad at picking "#25, #27"
        for 6 and 4, so press the keys for them."""
        wanted = [_SAME_KEY.get(ch, ch) for ch in text if not ch.isspace()]
        if not wanted or any(k not in keys for k in wanted):
            raise Refused("background_no_field")
        for k in wanted:
            if stop.is_set():
                raise Refused("stopped")
            self.press(self._current(keys[k]))
        return "ax-press"

    def _type(self, text: str, app: App | None, stop: Event) -> str:
        c = self.field
        hwnd = _edit_window(c)
        if hwnd:
            if self.all_selected:
                _send(hwnd, 0xB1, 0, -1)
                self.all_selected = False
            units = text.replace("\r\n", "\n").replace("\n", "\r").encode("utf-16-le")
            for i in range(0, len(units), 2):
                if stop.is_set():
                    raise Refused("stopped")
                _send(hwnd, _WM_CHAR, units[i] | units[i + 1] << 8, 1)
            return "pid-events"
        line = text.rstrip("\n") if c.role in ("field", "combobox") else text
        if line != text and not in_front(app):
            raise Refused("background_keys")  # it would drop the Enter at the end
        how = self._set_value(line) if line else "pid-events"
        if line != text:
            time.sleep(0.1)  # the page takes the text a moment later
            self._keys(["return"], app)
        return how

    def _set_value(self, text: str) -> str:
        c = self.field
        p = _pattern(c.element, U.UIA_ValuePatternId, U.IUIAutomationValuePattern)
        if p is None or ("\n" in text and c.role in ("field", "combobox")):
            raise Refused("background_focus")
        try:
            if p.CurrentIsReadOnly:
                raise Refused("background_focus")
            before = "" if self.all_selected else p.CurrentValue or ""
            p.SetValue(before + text)
            self.all_selected = False
            end = time.monotonic() + 1.0  # a browser applies it a moment later
            while text and (p.CurrentValue or "") == before:
                if time.monotonic() > end:
                    raise Refused("background_focus")  # it took the call and changed nothing
                time.sleep(0.02)
        except comtypes.COMError as exc:
            raise Refused("background_focus") from exc
        return "ax-value"

    def _keys(self, keys: list[str], app: App) -> str:
        mods = {k.removeprefix("right") for k in keys if k in MODIFIERS}
        mains = [k for k in keys if k not in MODIFIERS]
        c = self.field
        hwnd = _edit_window(c) if c is not None else 0
        if mods == {"control"} and mains == ["a"] and c is not None:
            self.all_selected = True
            if hwnd:
                _send(hwnd, 0xB1, 0, -1)
            return "ax-focus"
        if mods:
            # Another thread's shortcuts look at the real keyboard, which is the user's.
            raise Refused("background_keys")
        if c is not None and not hwnd:
            if self.all_selected and mains in (["delete"], ["forwarddelete"]):
                p = _pattern(c.element, U.UIA_ValuePatternId, U.IUIAutomationValuePattern)
                if p is not None:
                    p.SetValue("")
                    self.all_selected = False
                    return "ax-value"
        wins = app_windows(app)
        if not hwnd:
            if not wins:
                raise Refused("no_target_app")
            if wins[0].cls.startswith(_OWN_FOCUS) and not in_front(app):
                raise Refused("background_keys")  # they drop keys while another window is in front
            hwnd = _keyboard_window(wins[0].hwnd)
        for k in mains:
            vk = VK_NAMES.get(k)
            if vk is None:
                raise Refused("bad_command")
            lparam = 1 | user32.MapVirtualKeyW(vk, 0) << 16 | (1 << 24 if vk in EXTENDED_VKS else 0)
            if not user32.PostMessageW(hwnd, _WM_KEYDOWN, vk, lparam):
                raise Refused("background_focus")
            user32.PostMessageW(hwnd, _WM_KEYUP, vk, ctypes.c_int(lparam | 0xC0000000).value)
        return "pid-events"


# ---------------------------------------------------------------------- helpers
def _pattern(element, pattern: int, interface):
    try:
        p = element.GetCurrentPattern(pattern)
        return p.QueryInterface(interface) if p else None
    except (comtypes.COMError, ValueError):
        return None


def _edit_window(c: Control) -> int:
    """The field's own window when it is a classic text box, else 0."""
    try:
        hwnd = c.element.CurrentNativeWindowHandle
    except comtypes.COMError:
        return 0
    return hwnd if hwnd and class_name(hwnd).lower().startswith(_EDIT) else 0


def _percent(now: float, view: float, size: int, delta: float) -> float:
    """Where a scroll bar goes for `delta` pixels; -1 leaves it alone.
    `view`: what part of the content shows, in percent."""
    if not delta or now < 0 or not 0 < view < 100:
        return -1
    hidden = size * (100 - view) / view
    to = min(100.0, max(0.0, now + delta / hidden * 100))
    return -1 if abs(to - now) < 0.01 else to


def _press_classic_button(c: Control) -> bool:
    """A plain Win32 button: tell its window it was clicked, as the button
    itself does at the end of a click. A simulated click would first make the
    window active, in front of the user's."""
    try:
        hwnd = c.element.CurrentNativeWindowHandle
    except comtypes.COMError:
        return False
    if not hwnd or class_name(hwnd).lower() != "button" or user32.GetWindowLongPtrW(hwnd, -16) & 0xF > 1:
        return False  # not a push button (a check box changes by itself when clicked)
    ident = user32.GetDlgCtrlID(hwnd)
    return bool(user32.PostMessageW(user32.GetAncestor(hwnd, 1), 0x111, ident & 0xFFFF, hwnd))  # WM_COMMAND


def _give_back(users: int, app: App) -> None:
    """If the app took the front because of what we did, undo that."""
    end = time.monotonic() + 0.12
    while time.monotonic() < end:
        if in_front(app):
            owner = app_of(users)
            if owner is not None:
                to_front(users, owner)
            return
        time.sleep(0.01)


def _alive(c: Control) -> bool:
    """Typing changes a field's value and may resize it; it is still the one."""
    try:
        return not c.element.CurrentIsPassword and bool(c.element.CurrentProcessId)
    except comtypes.COMError:
        return False


def _send(hwnd: int, message: int, wparam: int, lparam: int) -> None:
    """In order, and never waiting long for an app that hangs."""
    result = ctypes.c_size_t()
    if not user32.SendMessageTimeoutW(hwnd, message, wparam, lparam, 2, 2000, ctypes.byref(result)):
        raise Refused("app_not_responding")


def _point(x: int, y: int) -> int:
    return ctypes.c_int((y & 0xFFFF) << 16 | x & 0xFFFF).value


def _deepest(hwnd: int, x: float, y: float) -> tuple[int, int]:
    """The child window at a screen point, and the point inside it."""
    while True:
        p = w.POINT(round(x), round(y))
        user32.ScreenToClient(hwnd, ctypes.byref(p))
        child = user32.ChildWindowFromPointEx(hwnd, p, 1 | 2 | 4)  # not hidden, disabled or see-through ones
        if not child or child == hwnd:
            return hwnd, _point(p.x, p.y)
        hwnd = child


class _GuiThreadInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", w.DWORD), ("flags", w.DWORD), ("hwndActive", w.HWND), ("hwndFocus", w.HWND),
        ("hwndCapture", w.HWND), ("hwndMenuOwner", w.HWND), ("hwndMoveSize", w.HWND), ("hwndCaret", w.HWND),
        ("rcCaret", w.RECT),
    ]  # fmt: skip


def _keyboard_window(top: int) -> int:
    """Where this window's keys go: its own focused child, else itself."""
    info = _GuiThreadInfo(cbSize=ctypes.sizeof(_GuiThreadInfo))
    thread = user32.GetWindowThreadProcessId(top, None)
    if user32.GetGUIThreadInfo(thread, ctypes.byref(info)) and info.hwndFocus:
        if user32.GetAncestor(info.hwndFocus, 2) == top:
            return info.hwndFocus
    return top
