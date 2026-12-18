"""A small native Windows app for the tests to act on, so they never touch the
user's own windows. Prints what happens to it, one line per event.

    python tests/fixture_app.py "Title" X Y [--quiet]
"""

import ctypes
import sys
from ctypes import wintypes as w

ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
u = ctypes.WinDLL("user32", use_last_error=True)
k = ctypes.WinDLL("kernel32")
L = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(L, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
u.DefWindowProcW.argtypes, u.DefWindowProcW.restype = [w.HWND, w.UINT, w.WPARAM, w.LPARAM], L
u.CallWindowProcW.argtypes, u.CallWindowProcW.restype = [L, w.HWND, w.UINT, w.WPARAM, w.LPARAM], L
u.SetWindowLongPtrW.argtypes, u.SetWindowLongPtrW.restype = [w.HWND, ctypes.c_int, L], L
u.CreateWindowExW.restype = w.HWND
u.CreateWindowExW.argtypes = [
    w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID,
]  # fmt: skip
u.SendMessageW.argtypes, u.SendMessageW.restype = [w.HWND, w.UINT, w.WPARAM, w.LPARAM], L
u.MessageBoxW.argtypes = [w.HWND, w.LPCWSTR, w.LPCWSTR, w.UINT]
u.SetWindowTextW.argtypes = [w.HWND, w.LPCWSTR]
u.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
u.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
k.GetModuleHandleW.restype, k.GetModuleHandleW.argtypes = w.HMODULE, [w.LPCWSTR]

SECRET = "hunter2-never-read-me"


class WNDCLASS(ctypes.Structure):
    _fields_ = [
        ("style", w.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
        ("hInstance", w.HINSTANCE), ("hIcon", w.HICON), ("hCursor", w.HANDLE), ("hbrBackground", w.HBRUSH),
        ("lpszMenuName", w.LPCWSTR), ("lpszClassName", w.LPCWSTR),
    ]  # fmt: skip


def say(*parts):
    print(*parts, flush=True)


def get(h):
    b = ctypes.create_unicode_buffer(4096)
    u.GetWindowTextW(h, b, 4096)
    return b.value


def main(title, x, y, quiet):
    ids = {}

    @WNDPROC
    def proc(h, m, wp, lp):
        if m == 0x0111:  # WM_COMMAND
            who, what = wp & 0xFFFF, wp >> 16
            if who == 11 and what == 0x0300:
                say("name", repr(get(ids[11])))
            if who == 13 and what == 0:
                u.SetWindowTextW(ids[15], "Hello, " + get(ids[11]))
                say("hello", repr(get(ids[11])))
            if who == 14 and what == 0:
                say("dialog")
                r = u.MessageBoxW(h, "3 files will be gone. This cannot be undone.", "Delete everything?", 0x1)
                say("deleted" if r == 1 else "kept")
            return 0
        if m == 0x020A:
            say("wheel", ctypes.c_short(wp >> 16).value)
        if m in (0x0006,) and wp & 0xFFFF:
            say("activated")
        if m == 0x0002:
            u.PostQuitMessage(0)
            return 0
        return u.DefWindowProcW(h, m, wp, lp)

    inst = k.GetModuleHandleW(None)
    c = WNDCLASS(lpfnWndProc=proc, hInstance=inst, hbrBackground=6, lpszClassName="AgenticoFixture")
    u.RegisterClassW(ctypes.byref(c))
    top = u.CreateWindowExW(0, "AgenticoFixture", title, 0x00CF0000, x, y, 560, 400, None, None, inst, None)

    def child(cls, text, style, cx, cy, cw, ch, ident, ex=0):
        h = u.CreateWindowExW(ex, cls, text, 0x50000000 | style, cx, cy, cw, ch, top, ident, inst, None)
        ids[ident] = h
        return h

    child("STATIC", "Name", 0, 20, 20, 100, 24, 10)
    name = child("EDIT", "", 0x00810080, 130, 18, 360, 28, 11)
    child("STATIC", "Password", 0, 20, 60, 100, 24, 16)
    child("EDIT", SECRET, 0x00810080 | 0x20, 130, 58, 360, 28, 12)
    child("BUTTON", "Say hello", 0x00010000, 20, 110, 160, 40, 13)
    child("BUTTON", "Delete everything", 0x00010000, 200, 110, 200, 40, 14)
    child("STATIC", "Nothing yet", 0, 20, 170, 460, 24, 15)
    old = []

    @WNDPROC
    def edit(h, m, wp, lp):
        if m == 0x0102 and wp == 13:
            say("return", repr(get(h)))
            return 0
        if m == 0x0007:
            say("focused")
        return u.CallWindowProcW(old[0], h, m, wp, lp)

    old.append(u.SetWindowLongPtrW(name, -4, ctypes.cast(edit, ctypes.c_void_p).value))
    u.ShowWindow(top, 4 if quiet else 5)  # 4: shown without taking focus
    u.UpdateWindow(top)
    say("ready", top)
    msg = w.MSG()
    while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        u.TranslateMessage(ctypes.byref(msg))
        u.DispatchMessageW(ctypes.byref(msg))


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), "--quiet" in sys.argv)
