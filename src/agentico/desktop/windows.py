"""Which apps and windows there are."""

from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes as w
from dataclasses import dataclass, field
from functools import lru_cache

from freefall.act.windows import INPUT, _key_input

from .win32 import (
    DWMWA_CLOAKED,
    DWMWA_EXTENDED_FRAME_BOUNDS,
    ENUMPROC,
    GA_ROOT,
    GWL_EXSTYLE,
    MONITORPROC,
    WS_EX_TRANSPARENT,
    class_name,
    dwmapi,
    kernel32,
    title,
    user32,
)

Rect = tuple[int, int, int, int]  # left, top, right, bottom, in screen pixels

# The desktop and the taskbar are not an app the user is working in.
SHELL = {
    "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "NotifyIconOverflowWindow",
    "TopLevelWindowForOverflowXamlIsland", "XamlExplorerHostIslandWindow", "ForegroundStaging",
}  # fmt: skip
_FRAME_HOST = "ApplicationFrameWindow"  # a Store app's outer window belongs to another process


@dataclass(frozen=True)
class App:
    """One running program. The start time tells a reused process id apart."""

    pid: int
    started: int
    exe: str
    name: str = field(compare=False)


@dataclass(frozen=True)
class Window:
    hwnd: int
    rect: Rect
    cls: str
    title: str = ""


@dataclass(frozen=True)
class Monitor:
    id: int
    rect: Rect
    primary: bool


def _process(pid: int) -> tuple[int, str] | None:
    """(start time, exe path) of a running process, None when it is gone."""
    h = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        code = w.DWORD()
        if not kernel32.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:  # STILL_ACTIVE
            return None
        t = [w.FILETIME() for _ in range(4)]
        kernel32.GetProcessTimes(h, *(ctypes.byref(x) for x in t))
        size = w.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
        return t[0].dwHighDateTime << 32 | t[0].dwLowDateTime, buf.value
    finally:
        kernel32.CloseHandle(h)


_version = ctypes.WinDLL("version")
_version.GetFileVersionInfoSizeW.argtypes = [w.LPCWSTR, ctypes.c_void_p]
_version.GetFileVersionInfoW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p]
_version.VerQueryValueW.argtypes = [ctypes.c_void_p, w.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(w.UINT)]


@lru_cache(maxsize=128)
def _friendly_name(exe: str) -> str:
    """"Google Chrome", from the program's own description; else its file name."""
    stem = os.path.splitext(os.path.basename(exe))[0]
    size = _version.GetFileVersionInfoSizeW(exe, None)
    if not size:
        return stem
    data = ctypes.create_string_buffer(size)
    p, n = ctypes.c_void_p(), w.UINT()
    if (
        not _version.GetFileVersionInfoW(exe, 0, size, data)
        or not _version.VerQueryValueW(data, "\\VarFileInfo\\Translation", ctypes.byref(p), ctypes.byref(n))
        or n.value < 4
    ):
        return stem
    lang, page = ctypes.cast(p, ctypes.POINTER(w.WORD * 2)).contents
    key = f"\\StringFileInfo\\{lang:04x}{page:04x}\\FileDescription"
    if not _version.VerQueryValueW(data, key, ctypes.byref(p), ctypes.byref(n)) or not n.value:
        return stem
    return ctypes.wstring_at(p.value).strip() or stem


def pid_of(hwnd: int) -> int:
    pid = w.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _owner_pid(hwnd: int, cls: str | None = None) -> int:
    """0 for a Store app's frame that is still empty: the app is starting."""
    if (cls or class_name(hwnd)) == _FRAME_HOST:
        child = user32.FindWindowExW(hwnd, None, "Windows.UI.Core.CoreWindow", None)
        return pid_of(child) if child else 0
    return pid_of(hwnd)


def app_of(hwnd: int) -> App | None:
    pid = _owner_pid(hwnd)
    p = _process(pid) if pid else None
    if p is None:
        return None
    started, exe = p
    return App(pid, started, exe, _friendly_name(exe) if exe else "Unknown app")


def still_running(app: App) -> bool:
    p = _process(app.pid)
    return p is not None and p[0] == app.started


def rect_of(hwnd: int) -> Rect:
    """What is drawn: without the invisible resize borders Windows adds."""
    r = w.RECT()
    if dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r)) != 0:
        user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def _shown(hwnd: int) -> bool:
    if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
        return False
    cloaked = w.DWORD()  # on another virtual desktop, or a Store app put to sleep
    dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), 4)
    return not cloaked.value


def _top_level() -> list[int]:
    out: list[int] = []

    @ENUMPROC
    def each(hwnd, _):
        out.append(hwnd)
        return True

    user32.EnumWindows(each, 0)
    return out  # front to back


def app_windows(app: App) -> list[Window]:
    """The app's visible windows, front first. Empty when it has ended."""
    if not still_running(app):
        return []
    out = []
    for hwnd in _top_level():
        if not _shown(hwnd):
            continue
        cls = class_name(hwnd)
        if cls in SHELL or _owner_pid(hwnd, cls) != app.pid:
            continue
        r = rect_of(hwnd)
        if r[2] - r[0] > 1 and r[3] - r[1] > 1:
            out.append(Window(hwnd, r, cls, title(hwnd)))
    return out


def visible_windows() -> list[Window]:
    """Every window on the screen, front first."""
    out = []
    for hwnd in _top_level():
        if _shown(hwnd) and title(hwnd) and class_name(hwnd) not in SHELL:
            r = rect_of(hwnd)
            if r[2] - r[0] > 40 and r[3] - r[1] > 40:
                out.append(Window(hwnd, r, class_name(hwnd), title(hwnd)))
    return out


def front_app() -> App | None:
    """The app the user is working in: the front window that is not ours, not
    the taskbar and not the desktop."""
    for hwnd in _top_level():
        if not _shown(hwnd) or not title(hwnd) or class_name(hwnd) in SHELL:
            continue
        if user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE) & WS_EX_TRANSPARENT:
            continue  # an overlay of some tool
        r = rect_of(hwnd)
        if r[2] - r[0] < 80 or r[3] - r[1] < 40:
            continue
        app = app_of(hwnd)
        if app is not None and app.pid != os.getpid():
            return app
    return None


def in_front(app: App) -> bool:
    hwnd = user32.GetForegroundWindow()
    return bool(hwnd) and _owner_pid(hwnd) == app.pid


def window_at(x: float, y: float) -> int | None:
    """The top-level window the user sees at a point."""
    hwnd = user32.WindowFromPoint(w.POINT(round(x), round(y)))
    return user32.GetAncestor(hwnd, GA_ROOT) if hwnd else None


def covered(app: App) -> bool:
    """Another window hides some of the app's front window."""
    for left, top, right, bottom in [win.rect for win in app_windows(app)[:1]]:
        for fx, fy in ((0.5, 0.5), (0.15, 0.15), (0.85, 0.15), (0.15, 0.85), (0.85, 0.85)):
            hwnd = window_at(left + fx * (right - left), top + fy * (bottom - top))
            if hwnd is None or _owner_pid(hwnd) != app.pid:
                return True
    return False


def app_window_at(app: App, x: float, y: float) -> Window | None:
    """The app's own window at a point, even when another app covers it."""
    for win in app_windows(app):
        left, top, right, bottom = win.rect
        if left <= x < right and top <= y < bottom:
            return win
    return None


def monitors() -> list[Monitor]:
    out: list[Monitor] = []

    @MONITORPROC
    def each(_h, _dc, r, _):
        r = r.contents
        out.append(Monitor(len(out) + 1, (r.left, r.top, r.right, r.bottom), r.left == 0 and r.top == 0))
        return True

    user32.EnumDisplayMonitors(None, None, each, 0)
    return out


def monitor_of(app: App | None) -> Monitor:
    """The screen showing most of the app's front window, else the pointer's."""
    screens = monitors()
    for win in app_windows(app)[:1] if app is not None else []:

        def shared(m: Monitor, a: Rect = win.rect) -> int:
            b = m.rect
            return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))

        best = max(screens, key=shared)
        if shared(best):
            return best
    x, y = pointer()
    for m in screens:
        if m.rect[0] <= x < m.rect[2] and m.rect[1] <= y < m.rect[3]:
            return m
    return next((m for m in screens if m.primary), screens[0])


def pointer() -> tuple[int, int]:
    p = w.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def bring_to_front(app: App) -> bool:
    wins = app_windows(app)
    hwnd = wins[0].hwnd if wins else _minimized(app)
    if not hwnd:
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindowAsync(hwnd, 9)  # SW_RESTORE
    return to_front(hwnd, app)


class _LastInput(ctypes.Structure):
    _fields_ = [("size", w.UINT), ("time", w.DWORD)]


def _last_input() -> int:
    info = _LastInput(ctypes.sizeof(_LastInput))
    user32.GetLastInputInfo(ctypes.byref(info))
    return info.time


def idle_seconds() -> float:
    """Since the user's last key or mouse movement. Windows also counts the
    key to_front() taps, so that one is left out."""
    last = _last_input()
    users, tap = _tapped
    return ((kernel32.GetTickCount() - (users if last == tap else last)) & 0xFFFFFFFF) / 1000


class _Flash(ctypes.Structure):
    _fields_ = [("size", w.UINT), ("hwnd", w.HWND), ("flags", w.DWORD), ("count", w.UINT), ("every", w.DWORD)]


def flash(app: App) -> None:
    """Its taskbar button lights up until the user goes there."""
    for win in app_windows(app)[:1]:
        user32.FlashWindowEx(ctypes.byref(_Flash(ctypes.sizeof(_Flash), win.hwnd, 0x2 | 0xC, 0, 0)))


def _minimized(app: App) -> int:
    for h in _top_level():
        if user32.IsWindowVisible(h) and user32.IsIconic(h) and title(h) and app_of(h) == app:
            return h
    return 0


_tapped = (-1, -1)  # the user's last input before our tap, and the tap


def to_front(hwnd: int, app: App) -> bool:
    """Windows lets a program do this only after input that was its own, so
    tap a key that does nothing first."""
    global _tapped
    for _ in range(10):
        if in_front(app):
            return True
        last = _last_input()
        users = _tapped[0] if last == _tapped[1] else last
        tap = (INPUT * 2)(_key_input(vk=0xE8), _key_input(vk=0xE8, flags=2))  # an unassigned key
        user32.SendInput(2, tap, ctypes.sizeof(INPUT))
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.05)
        _tapped = users, _last_input()
    return in_front(app)
