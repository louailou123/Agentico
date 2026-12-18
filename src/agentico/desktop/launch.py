"""`open "Name"`: an app from the Start menu, a folder, or a web link.

Only what Windows itself lists as an app can be started. A path, a script or
a command line is never run.
"""

from __future__ import annotations

import ctypes
import os
import re
import time
import unicodedata
import uuid
from ctypes import wintypes as w
from dataclasses import dataclass

import comtypes.client
from freefall.open_links import instant_link, link_error

from . import Refused
from .win32 import class_name, title, user32
from .windows import (
    SHELL,
    App,
    _shown,
    _top_level,
    app_of,
    app_windows,
    bring_to_front,
    in_front,
    still_running,
    to_front,
)

_shell32 = ctypes.WinDLL("shell32")
_shell32.ShellExecuteW.restype = ctypes.c_ssize_t
_shell32.ShellExecuteW.argtypes = [w.HWND, w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, ctypes.c_int]
_shlwapi = ctypes.WinDLL("shlwapi")
_shlwapi.AssocQueryStringW.restype = ctypes.c_long
_shlwapi.AssocQueryStringW.argtypes = [w.DWORD, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.LPWSTR, ctypes.POINTER(w.DWORD)]
_ASSOCSTR_EXECUTABLE = 2
_SHOW, _SHOW_BEHIND = 1, 4

# Names people use for apps whose own name is different in each language.
_ALIASES = {
    "settings": "windows.immersivecontrolpanel", "parametres": "windows.immersivecontrolpanel",
    "file explorer": "microsoft.windows.explorer", "explorer": "microsoft.windows.explorer",
    "files": "microsoft.windows.explorer", "control panel": "microsoft.windows.controlpanel",
    "notepad": "microsoft.windowsnotepad", "calculator": "microsoft.windowscalculator",
    "camera": "microsoft.windowscamera", "photos": "microsoft.windows.photos", "paint": "microsoft.paint",
    "clock": "microsoft.windowsalarms", "snipping tool": "microsoft.screensketch",
    "task manager": "taskmgr", "edge": "msedge", "chrome": "chrome", "browser": "",
}  # fmt: skip
_FOLDERS = {
    "downloads": "374DE290-123F-4565-9164-39C4925E467B", "telechargements": "374DE290-123F-4565-9164-39C4925E467B",
    "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7", "desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
    "bureau": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641", "pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "images": "33E28130-4E1E-4676-835A-98395C3BC3BB", "music": "4BD8D571-6D19-48D3-BE97-422220080E43",
    "musique": "4BD8D571-6D19-48D3-BE97-422220080E43", "videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
    "home": "5E6C858F-0E22-4760-9AFE-EA3317B67173",
}  # fmt: skip


@dataclass(frozen=True)
class Opened:
    kind: str  # app | folder | url | draft
    app: App | None
    name: str


def plain(name: str) -> str:
    """Lower case, no accents, single spaces: how names are compared."""
    s = unicodedata.normalize("NFKD", name.strip()).casefold()
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(re.sub(r"\.(exe|lnk|app)$", "", s).split())


def installed_apps() -> list[tuple[str, str]]:
    """(name, id) of everything in the Start menu's list of apps."""
    shell = comtypes.client.CreateObject("Shell.Application", dynamic=True)
    items = shell.NameSpace("shell:AppsFolder").Items()
    return [(it.Name, it.Path) for it in (items.Item(i) for i in range(items.Count))]


def pick(query: str, apps: list[tuple[str, str]]) -> tuple[str, str] | None:
    """The app meant by a name, None when nothing is close. A path never matches."""
    q = plain(query)
    if not q or re.search(r'[\\/:*?"<>|]', q):
        return None
    alias = _ALIASES.get(q)
    skip = ("uninstall", "desinstaller", "readme", "help", "aide ")  # shortcuts beside an app

    def rank(item: tuple[str, str]) -> int:
        name, ident = plain(item[0]), item[1].casefold()
        if name == q:
            return 0
        if alias and alias in ident:
            return 1
        if any(name.startswith(s) for s in skip) or ident.startswith(("http:", "https:")):
            return 99
        words = name.split()
        if name.startswith(q + " ") or q in words:
            return 2
        if all(part in words for part in q.split()):
            return 3
        if len(q) >= 4 and (name.startswith(q) or q.replace(" ", "") in ident.split("_")[0].split("\\")[-1]):
            return 4
        return 99

    best = min(apps, key=lambda it: (rank(it), len(it[0])), default=None)
    return best if best is not None and rank(best) < 99 else None


def running(names: set[str]) -> App | None:
    """An app that is open now under one of these names, front first."""
    seen: set[int] = set()
    for hwnd in _top_level():
        if not _shown(hwnd) or not title(hwnd) or class_name(hwnd) in SHELL:
            continue
        app = app_of(hwnd)
        if app is None or app.pid in seen or app.pid == os.getpid():
            continue
        seen.add(app.pid)
        stem = os.path.splitext(os.path.basename(app.exe))[0]
        own = {plain(app.name), plain(stem), plain(title(hwnd))}
        if own & names:
            return app
    return None


def _folder_path(name: str) -> str | None:
    guid = _FOLDERS.get(plain(name))
    if guid is None:
        return None
    out = ctypes.c_wchar_p()
    raw = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(guid).bytes_le)
    if _shell32.SHGetKnownFolderPath(ctypes.byref(raw), 0, None, ctypes.byref(out)) != 0:
        return None
    path = out.value
    ctypes.windll.ole32.CoTaskMemFree(out)
    return path


def _windows_now() -> set[int]:
    return {h for h in _top_level() if _shown(h) and title(h) and class_name(h) not in SHELL}


def open_target(name: str, front: bool | None, timeout: float = 12.0) -> Opened:
    """Open it, or switch to it when it is open. `front`: True brings it
    forward or fails (Drive), None brings it forward if Windows lets it, False
    leaves the window the user is in in front."""
    name = name.strip()
    if link_error(name):
        raise Refused(link_error(name))
    link = instant_link(name)
    if link:
        kind = "draft" if link.lower().startswith("mailto:") else "url"
        return _start(link, None, kind, name, front, timeout)
    folder = _folder_path(name)
    if folder:
        return _start(folder, None, "folder", name, front, timeout)
    q = plain(name)
    found = pick(name, installed_apps())
    names = {q} | ({plain(found[0])} if found else set())
    app = running(names)
    if app is not None:
        if front is not False and not bring_to_front(app) and front:
            raise Refused("app_not_in_front")
        return Opened("app", app, app.name)
    if found is None:
        raise Refused("open_not_found")
    return _start(f"shell:AppsFolder\\{found[1]}", names, "app", found[0], front, timeout)


def _browser(link: str) -> str:
    """The program that opens such links."""
    size = w.DWORD(1024)
    buf = ctypes.create_unicode_buffer(size.value)
    scheme = link.partition(":")[0]
    if _shlwapi.AssocQueryStringW(0, _ASSOCSTR_EXECUTABLE, scheme, None, buf, ctypes.byref(size)) != 0:
        return ""
    return buf.value


def _windows_of(exe: str) -> list[int]:
    """A program's windows, front first, with the minimised ones."""
    out = []
    for h in _top_level():
        if (_shown(h) or user32.IsWindowVisible(h) and user32.IsIconic(h)) and title(h) and class_name(h) not in SHELL:
            app = app_of(h)
            if app is not None and app.exe.lower() == exe.lower() and app.pid != os.getpid():
                out.append(h)
    return out


def _start(target: str, names: set[str] | None, kind: str, name: str, front: bool | None, timeout: float) -> Opened:
    before, was = _windows_now(), user32.GetForegroundWindow()
    browser = _browser(target) if kind == "url" else ""
    patience = 0.6 if browser and _windows_of(browser) else 2
    if _shell32.ShellExecuteW(None, None, target, None, None, _SHOW_BEHIND if front is False else _SHOW) <= 32:
        raise Refused("open_not_found")
    app, hwnd, end = None, 0, time.monotonic() + timeout
    while app is None and time.monotonic() < end:
        time.sleep(0.1)
        for hwnd in _windows_now() - before:
            app = app_of(hwnd)
            if app is not None and app.pid != os.getpid():
                break
            app = None
        if app is None and time.monotonic() > end - timeout + patience:
            # No new window: it was open already and showed a tab or itself.
            fg = user32.GetForegroundWindow()
            if names:
                app = running(names)
            elif browser and (open_already := _windows_of(browser)):
                fg = open_already[0]  # a new tab, perhaps in a window still minimised
                app = app_of(fg)
            elif fg and fg != was:
                app = app_of(fg)
            hwnd = fg
    if app is None:
        if kind == "app":
            raise Refused("open_no_window")
        return Opened(kind, None, name)
    if front is not False:
        if not in_front(app):
            bring_to_front(app)
    else:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, _SHOW_BEHIND)
            _put_below(app, was)
        _keep_behind(app, was)
    return Opened(kind, app, app.name if kind != "app" else name)


def _keep_behind(app: App, was: int | None) -> None:
    """Most apps come forward by themselves when they start. Give the user
    their window back, a few times: some apps try again while loading."""
    owner = app_of(was) if was and user32.IsWindow(was) else None
    if owner is None:
        return
    end = time.monotonic() + 1.0
    while time.monotonic() < end and still_running(app):
        if in_front(app):
            to_front(was, owner)
            _put_below(app, was)
        time.sleep(0.1)


def _put_below(app: App, hwnd: int | None) -> None:
    for win in app_windows(app) if hwnd else ():
        user32.SetWindowPos(win.hwnd, hwnd, 0, 0, 0, 0, 0x1 | 0x2 | 0x10)  # no new size, place or focus
