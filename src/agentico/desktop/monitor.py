"""Watches for the talk shortcut, Esc twice, and the user taking over.

Input is read with Windows' raw input messages, which arrive beside the normal
ones: nothing is delayed or swallowed, unlike with a hook. The mouse and
keyboard are only watched while a task runs. What the agent itself posts
carries its tag and is ignored. No key is stored or passed on.
"""

from __future__ import annotations

import ctypes
import threading
import time
from collections import deque
from collections.abc import Callable
from ctypes import wintypes as w

from freefall._win32 import OUR_TAG

from .win32 import WNDPROC, kernel32, user32

_WM_INPUT, _WM_HOTKEY, _WM_TIMER, _WM_APP = 0xFF, 0x312, 0x113, 0x8000
_ESC = 0x1B
_MODS = {"alt": 1, "ctrl": 2, "shift": 4, "win": 8}
_KEYS = {"space": 0x20, "tab": 0x09, "insert": 0x2D, "pause": 0x13, "capslock": 0x14}
_KEYS |= {f"f{n}": 0x6F + n for n in range(1, 25)}
_KEYS |= {c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"}


def parse_shortcut(text: str) -> tuple[int, int]:
    """("ctrl+shift+space") -> (modifiers, key). ValueError says what is wrong."""
    *mods, key = [p.strip().lower() for p in text.split("+")]
    if key not in _KEYS:
        raise ValueError(f"“{key}” cannot be used. Use a letter, a digit, Space or F1 to F24.")
    if any(m not in _MODS for m in mods):
        raise ValueError("Use Ctrl, Alt, Shift or Win with one more key.")
    if not mods and not key.startswith("f"):
        raise ValueError("Add Ctrl, Alt or Shift, or that key could not be typed any more.")
    if set(mods) == {"ctrl", "alt"}:
        raise ValueError("Ctrl+Alt is AltGr on French and other keyboards. Add Shift, or use another pair.")
    if set(mods) == {"shift"} and not key.startswith("f"):
        raise ValueError("Shift with a letter is how capitals are typed. Add Ctrl or Alt.")
    return sum(_MODS[m] for m in set(mods)), _KEYS[key]


class Takeover:
    """Decides from single input events; no Windows calls, so it can be tested."""

    def __init__(self) -> None:
        self._moves: deque[float] = deque(maxlen=3)
        self._esc_at = -10.0
        self._esc_down = False

    def mouse(self, t: float, moved: bool, button: bool) -> str | None:
        if button:
            return "input"
        if not moved:
            return None
        self._moves.append(t)  # a bumped desk is one or two; a hand on the mouse is many
        return "input" if len(self._moves) == 3 and t - self._moves[0] <= 0.25 else None

    def key(self, t: float, vk: int, down: bool) -> str | None:
        if vk == _ESC:
            if not down:
                self._esc_down = False
                return None
            if self._esc_down:
                return None  # held down, repeating
            self._esc_down = True
            twice, self._esc_at = t - self._esc_at <= 1.0, t
            if twice:
                self._esc_at = -10.0
                return "escape"
        return "input" if down else None


class _Device(ctypes.Structure):
    _fields_ = [("page", w.USHORT), ("usage", w.USHORT), ("flags", w.DWORD), ("target", w.HWND)]


class _Header(ctypes.Structure):
    _fields_ = [("type", w.DWORD), ("size", w.DWORD), ("device", w.HANDLE), ("wparam", w.WPARAM)]


class _Mouse(ctypes.Structure):
    _fields_ = [
        ("flags", w.USHORT), ("buttons", w.ULONG), ("raw", w.ULONG), ("dx", w.LONG), ("dy", w.LONG), ("extra", w.ULONG),
    ]  # fmt: skip


class _Keyboard(ctypes.Structure):
    _fields_ = [
        ("make", w.USHORT), ("flags", w.USHORT), ("reserved", w.USHORT), ("vk", w.USHORT), ("message", w.UINT),
        ("extra", w.ULONG),
    ]  # fmt: skip


class _Data(ctypes.Union):
    _fields_ = [("mouse", _Mouse), ("keyboard", _Keyboard)]


class _Raw(ctypes.Structure):
    _fields_ = [("header", _Header), ("data", _Data)]


class _WndClass(ctypes.Structure):
    _fields_ = [
        ("style", w.UINT), ("proc", WNDPROC), ("cls_extra", ctypes.c_int), ("wnd_extra", ctypes.c_int),
        ("instance", w.HINSTANCE), ("icon", w.HICON), ("cursor", w.HANDLE), ("background", w.HBRUSH),
        ("menu", w.LPCWSTR), ("name", w.LPCWSTR),
    ]  # fmt: skip


user32.CreateWindowExW.restype = w.HWND
user32.CreateWindowExW.argtypes = [
    w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.HWND, w.HMENU,
    w.HINSTANCE, w.LPVOID,
]  # fmt: skip
user32.SetTimer.argtypes = [w.HWND, ctypes.c_size_t, w.UINT, ctypes.c_void_p]
user32.KillTimer.argtypes = [w.HWND, ctypes.c_size_t]


class Monitor:
    """`on_event("escape" | "input")` and `on_shortcut(down, seconds)` are
    called on this object's own thread."""

    def __init__(self, on_event: Callable[[str], None], on_shortcut: Callable[[bool, float], None]) -> None:
        self.on_event, self.on_shortcut = on_event, on_shortcut
        self._decide = Takeover()
        self._hwnd = 0
        self._key = 0
        self._down_at: float | None = None
        self._calls: deque[tuple[Callable, threading.Event, list]] = deque()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name="input-monitor", daemon=True)
        self._thread.start()
        if not self._ready.wait(5) or not self._hwnd:
            raise OSError("Windows did not let Agentico watch for its shortcut.")

    # ------------------------------------------------------------------ from any thread
    def _on_thread(self, fn: Callable) -> object:
        done, out = threading.Event(), []
        self._calls.append((fn, done, out))
        user32.PostMessageW(self._hwnd, _WM_APP, 0, 0)
        if not done.wait(5):
            raise OSError("the input monitor does not answer")
        return out[0]

    def set_shortcut(self, text: str) -> bool:
        """False: another program has it already."""
        mods, key = parse_shortcut(text)

        def go() -> bool:
            user32.UnregisterHotKey(self._hwnd, 1)
            self._key = key
            return bool(user32.RegisterHotKey(self._hwnd, 1, mods | 0x4000, key))  # no repeats while held

        return bool(self._on_thread(go))

    def watch(self, on: bool) -> bool:
        """Watch the mouse and keyboard, or stop watching them."""

        def go() -> bool:
            self._decide = Takeover()
            flags, target = (0x100, self._hwnd) if on else (0x1, None)  # also when another app is in front
            devices = (_Device * 2)(_Device(1, 2, flags, target), _Device(1, 6, flags, target))
            return bool(user32.RegisterRawInputDevices(devices, 2, ctypes.sizeof(_Device)))

        return bool(self._on_thread(go))

    def close(self) -> None:
        if self._thread.is_alive():
            self._on_thread(lambda: user32.PostQuitMessage(0) or True)
            self._thread.join(2)

    # ------------------------------------------------------------------ its thread
    def _run(self) -> None:
        proc = WNDPROC(self._message)
        instance = kernel32.GetModuleHandleW(None)
        name = f"AgenticoMonitor{id(self)}"
        cls = _WndClass(proc=proc, instance=instance, name=name)
        user32.RegisterClassW(ctypes.byref(cls))
        self._hwnd = user32.CreateWindowExW(0, name, None, 0, 0, 0, 0, 0, w.HWND(-3), None, instance, None) or 0
        self._ready.set()
        msg = w.MSG()
        while self._hwnd and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.DispatchMessageW(ctypes.byref(msg))
        user32.UnregisterHotKey(self._hwnd, 1)
        user32.DestroyWindow(self._hwnd)

    def _message(self, hwnd, message, wparam, lparam):
        try:
            if message == _WM_INPUT:
                self._input(lparam)
            elif message == _WM_HOTKEY and self._down_at is None:
                self._down_at = time.monotonic()
                user32.SetTimer(hwnd, 1, 15, None)
                self.on_shortcut(True, 0.0)
            elif message == _WM_TIMER and self._down_at is not None:
                if not user32.GetAsyncKeyState(self._key) & 0x8000:
                    user32.KillTimer(hwnd, 1)
                    seconds, self._down_at = time.monotonic() - self._down_at, None
                    self.on_shortcut(False, seconds)
            elif message == _WM_APP:
                while self._calls:
                    fn, done, out = self._calls.popleft()
                    out.append(fn())
                    done.set()
        except Exception:  # an exception must not cross into Windows
            import traceback

            traceback.print_exc()
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    def _input(self, handle: int) -> None:
        raw, size = _Raw(), w.UINT(ctypes.sizeof(_Raw))
        got = user32.GetRawInputData(handle, 0x10000003, ctypes.byref(raw), ctypes.byref(size), ctypes.sizeof(_Header))
        if got in (0, 0xFFFFFFFF):
            return
        t = time.monotonic()
        if raw.header.type == 0:
            m = raw.data.mouse
            if m.extra == OUR_TAG:
                return
            what = self._decide.mouse(t, bool(m.dx or m.dy), bool(m.buttons & 0xFFFF))
        elif raw.header.type == 1:
            k = raw.data.keyboard
            if k.extra == OUR_TAG or k.vk == 0xFF:
                return
            what = self._decide.key(t, k.vk, not k.flags & 1)
        else:
            return
        if what:
            self.on_event(what)
