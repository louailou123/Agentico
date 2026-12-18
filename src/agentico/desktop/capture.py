"""Pictures of the screen, or of one app's windows only.

Password fields are painted over before the picture is compressed, so their
pixels never leave this module.
"""

from __future__ import annotations

import ctypes
import io
from ctypes import wintypes as w
from dataclasses import dataclass

import mss
from mss.exception import ScreenShotError
from PIL import Image, ImageDraw

from .win32 import PW_RENDERFULLCONTENT, gdi32, user32
from .windows import App, Rect, app_windows

MAX_EDGE = 1536
QUALITY = 78


@dataclass(frozen=True)
class Shot:
    jpeg: bytes
    width: int
    height: int
    region: Rect  # what part of the screen it shows

    @property
    def origin_size(self) -> tuple[int, int, int, int]:
        left, top, right, bottom = self.region
        return left, top, right - left, bottom - top

    def to_shot(self, rect: Rect) -> tuple[float, float, float, float]:
        x, y, rw, rh = self.origin_size
        kx, ky = self.width / rw, self.height / rh
        return (rect[0] - x) * kx, (rect[1] - y) * ky, (rect[2] - x) * kx, (rect[3] - y) * ky


def _finish(im: Image.Image, region: Rect, masks: list[Rect]) -> Shot:
    draw = ImageDraw.Draw(im)
    x, y = region[:2]
    for left, top, right, bottom in masks:
        # A little wider on each side: shrinking blends neighbours in.
        draw.rectangle((left - x - 2, top - y - 2, right - x + 1, bottom - y + 1), "black")
    k = min(1.0, MAX_EDGE / max(im.size))
    if k < 1:
        size = (round(im.width * k), round(im.height * k))
        im = im.resize(size, Image.Resampling.BILINEAR, reducing_gap=2.0)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=QUALITY)
    return Shot(out.getvalue(), im.width, im.height, region)


_screen = None


def screen(region: Rect, masks: list[Rect]) -> Shot | None:
    """What is on the screen there, or None when Windows gives nothing (the
    PC is locked, or just woke up). Agentico's own windows are left out
    (WDA_EXCLUDEFROMCAPTURE). Call from one thread only."""
    global _screen
    left, top, right, bottom = region
    box = {"left": left, "top": top, "width": right - left, "height": bottom - top}
    for _ in range(2):  # its handles die with a display change: then once more with new ones
        try:
            _screen = _screen or mss.MSS()
            raw = _screen.grab(box)
            break
        except (ScreenShotError, OSError):
            _screen = None
    else:
        return None
    return _finish(Image.frombytes("RGB", raw.size, bytes(raw.bgra), "raw", "BGRX"), region, masks)


class _BitmapInfo(ctypes.Structure):
    _fields_ = [
        ("biSize", w.DWORD), ("biWidth", w.LONG), ("biHeight", w.LONG), ("biPlanes", w.WORD), ("biBitCount", w.WORD),
        ("biCompression", w.DWORD), ("biSizeImage", w.DWORD), ("biXPelsPerMeter", w.LONG),
        ("biYPelsPerMeter", w.LONG), ("biClrUsed", w.DWORD), ("biClrImportant", w.DWORD),
    ]  # fmt: skip


def _window_picture(hwnd: int) -> tuple[Image.Image, int, int] | None:
    """The window as it draws itself, even when covered, and its position."""
    if user32.IsHungAppWindow(hwnd):
        return None  # it would not answer, and PrintWindow would wait for it
    r = w.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    width, height = r.right - r.left, r.bottom - r.top
    if width <= 0 or height <= 0:
        return None
    dc = user32.GetDC(None)
    mem = gdi32.CreateCompatibleDC(dc)
    bmp = gdi32.CreateCompatibleBitmap(dc, width, height)
    old = gdi32.SelectObject(mem, bmp)
    try:
        if not user32.PrintWindow(hwnd, mem, PW_RENDERFULLCONTENT):
            return None
        gdi32.SelectObject(mem, old)
        info = _BitmapInfo(ctypes.sizeof(_BitmapInfo), width, -height, 1, 32)
        buf = ctypes.create_string_buffer(width * height * 4)
        if not gdi32.GetDIBits(mem, bmp, 0, height, buf, ctypes.byref(info), 0):
            return None
        return Image.frombytes("RGB", (width, height), buf.raw, "raw", "BGRX"), r.left, r.top
    finally:
        gdi32.SelectObject(mem, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(None, dc)


def app_only(app: App, masks: list[Rect]) -> Shot | None:
    """Only this app's windows, at their places, on grey. None when it has
    none. Nothing of any other app is in it."""
    wins = app_windows(app)
    if not wins:
        return None
    region = (
        min(x.rect[0] for x in wins), min(x.rect[1] for x in wins),
        max(x.rect[2] for x in wins), max(x.rect[3] for x in wins),
    )  # fmt: skip
    im = Image.new("RGB", (region[2] - region[0], region[3] - region[1]), (128, 128, 128))
    drawn = False
    for win in reversed(wins):  # back to front
        got = _window_picture(win.hwnd)
        if got is None:
            continue
        pic, x, y = got
        # Without the invisible borders, which PrintWindow paints black.
        box = (win.rect[0] - x, win.rect[1] - y, win.rect[2] - x, win.rect[3] - y)
        im.paste(pic.crop(box), (win.rect[0] - region[0], win.rect[1] - region[1]))
        drawn = True
    return _finish(im, region, masks) if drawn else None
