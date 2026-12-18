"""The Win32 calls Agentico uses, declared once with their types."""

from __future__ import annotations

import ctypes
from ctypes import wintypes as w

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
ENUMPROC = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
MONITORPROC = ctypes.WINFUNCTYPE(w.BOOL, w.HMONITOR, w.HDC, ctypes.POINTER(w.RECT), w.LPARAM)


def _declare(lib, name, res, *args):
    f = getattr(lib, name)
    f.restype, f.argtypes = res, list(args)
    return f


P = ctypes.POINTER
for lib, name, res, *args in (
    (user32, "EnumWindows", w.BOOL, ENUMPROC, w.LPARAM),
    (user32, "EnumDisplayMonitors", w.BOOL, w.HDC, P(w.RECT), MONITORPROC, w.LPARAM),
    (user32, "IsWindowVisible", w.BOOL, w.HWND),
    (user32, "IsWindow", w.BOOL, w.HWND),
    (user32, "IsIconic", w.BOOL, w.HWND),
    (user32, "IsWindowEnabled", w.BOOL, w.HWND),
    (user32, "IsHungAppWindow", w.BOOL, w.HWND),
    (user32, "GetForegroundWindow", w.HWND),
    (user32, "SetForegroundWindow", w.BOOL, w.HWND),
    (user32, "GetWindowThreadProcessId", w.DWORD, w.HWND, P(w.DWORD)),
    (user32, "GetWindowRect", w.BOOL, w.HWND, P(w.RECT)),
    (user32, "GetClassNameW", ctypes.c_int, w.HWND, w.LPWSTR, ctypes.c_int),
    (user32, "InternalGetWindowText", ctypes.c_int, w.HWND, w.LPWSTR, ctypes.c_int),
    (user32, "GetAncestor", w.HWND, w.HWND, w.UINT),
    (user32, "GetWindowLongPtrW", LRESULT, w.HWND, ctypes.c_int),
    (user32, "SetWindowLongPtrW", LRESULT, w.HWND, ctypes.c_int, LRESULT),
    (user32, "SetWindowDisplayAffinity", w.BOOL, w.HWND, w.DWORD),
    (user32, "GetLayeredWindowAttributes", w.BOOL, w.HWND, P(w.DWORD), P(w.BYTE), P(w.DWORD)),
    (user32, "WindowFromPoint", w.HWND, w.POINT),
    (user32, "RealChildWindowFromPoint", w.HWND, w.HWND, w.POINT),
    (user32, "ChildWindowFromPointEx", w.HWND, w.HWND, w.POINT, w.UINT),
    (user32, "FindWindowExW", w.HWND, w.HWND, w.HWND, w.LPCWSTR, w.LPCWSTR),
    (user32, "ScreenToClient", w.BOOL, w.HWND, P(w.POINT)),
    (user32, "PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM),
    (user32, "SendMessageTimeoutW", LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT, P(ctypes.c_size_t)),
    (user32, "PrintWindow", w.BOOL, w.HWND, w.HDC, w.UINT),
    (user32, "GetDC", w.HDC, w.HWND),
    (user32, "ReleaseDC", ctypes.c_int, w.HWND, w.HDC),
    (user32, "GetDlgCtrlID", ctypes.c_int, w.HWND),
    (user32, "GetGUIThreadInfo", w.BOOL, w.DWORD, ctypes.c_void_p),
    (user32, "SetWindowPos", w.BOOL, w.HWND, w.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.UINT),
    (user32, "ShowWindowAsync", w.BOOL, w.HWND, ctypes.c_int),
    (user32, "SendInput", w.UINT, w.UINT, ctypes.c_void_p, ctypes.c_int),
    (user32, "SetCursorPos", w.BOOL, ctypes.c_int, ctypes.c_int),
    (user32, "GetCursorPos", w.BOOL, P(w.POINT)),
    (user32, "GetAsyncKeyState", ctypes.c_short, ctypes.c_int),
    (user32, "MapVirtualKeyW", w.UINT, w.UINT, w.UINT),
    (user32, "RegisterHotKey", w.BOOL, w.HWND, ctypes.c_int, w.UINT, w.UINT),
    (user32, "UnregisterHotKey", w.BOOL, w.HWND, ctypes.c_int),
    (user32, "DefWindowProcW", LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM),
    (user32, "DestroyWindow", w.BOOL, w.HWND),
    (user32, "PostThreadMessageW", w.BOOL, w.DWORD, w.UINT, w.WPARAM, w.LPARAM),
    (user32, "GetMessageW", ctypes.c_int, P(w.MSG), w.HWND, w.UINT, w.UINT),
    (user32, "DispatchMessageW", LRESULT, P(w.MSG)),
    (user32, "TranslateMessage", w.BOOL, P(w.MSG)),
    (user32, "GetRawInputData", w.UINT, w.HANDLE, w.UINT, ctypes.c_void_p, P(w.UINT), w.UINT),
    (user32, "RegisterRawInputDevices", w.BOOL, ctypes.c_void_p, w.UINT, w.UINT),
    (user32, "MonitorFromWindow", w.HMONITOR, w.HWND, w.DWORD),
    (kernel32, "OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD),
    (kernel32, "CloseHandle", w.BOOL, w.HANDLE),
    (kernel32, "GetExitCodeProcess", w.BOOL, w.HANDLE, P(w.DWORD)),
    (kernel32, "GetCurrentThreadId", w.DWORD),
    (kernel32, "GetModuleHandleW", w.HMODULE, w.LPCWSTR),
    (
        kernel32, "GetProcessTimes", w.BOOL,
        w.HANDLE, P(w.FILETIME), P(w.FILETIME), P(w.FILETIME), P(w.FILETIME),
    ),
    (kernel32, "QueryFullProcessImageNameW", w.BOOL, w.HANDLE, w.DWORD, w.LPWSTR, P(w.DWORD)),
    (gdi32, "CreateCompatibleDC", w.HDC, w.HDC),
    (gdi32, "CreateCompatibleBitmap", w.HBITMAP, w.HDC, ctypes.c_int, ctypes.c_int),
    (gdi32, "SelectObject", w.HGDIOBJ, w.HDC, w.HGDIOBJ),
    (gdi32, "DeleteObject", w.BOOL, w.HGDIOBJ),
    (gdi32, "DeleteDC", w.BOOL, w.HDC),
    (gdi32, "GetDIBits", ctypes.c_int, w.HDC, w.HBITMAP, w.UINT, w.UINT, ctypes.c_void_p, ctypes.c_void_p, w.UINT),
    (dwmapi, "DwmGetWindowAttribute", ctypes.c_long, w.HWND, w.DWORD, ctypes.c_void_p, w.DWORD),
):  # fmt: skip
    _declare(lib, name, res, *args)

GA_ROOT = 2
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE, WS_EX_LAYERED = 0x20, 0x80, 0x08000000, 0x80000
WDA_EXCLUDEFROMCAPTURE = 0x11
DWMWA_EXTENDED_FRAME_BOUNDS, DWMWA_CLOAKED = 9, 14
PW_RENDERFULLCONTENT = 2


def text(call, hwnd, size=512) -> str:
    buf = ctypes.create_unicode_buffer(size)
    call(hwnd, buf, size)
    return buf.value


def class_name(hwnd) -> str:
    return text(user32.GetClassNameW, hwnd, 256)


def title(hwnd) -> str:
    """Never waits for the window: GetWindowText asks our own windows with a
    message, and the desktop thread would wait for the main one."""
    return text(user32.InternalGetWindowText, hwnd)
