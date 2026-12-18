"""Colours, type and the pointer shape.

Agentico is a second pointer on the screen, so it speaks like a road sign: an
arrow and a plain label, set in Bahnschrift, the road-sign face Windows ships.
Windows' own Segoe does the rest. Fuchsia is the agent and nothing else; amber
means it needs you. A hollow arrow only shows; a filled one acts.
"""

from __future__ import annotations

import ctypes
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

SIGN, BODY = "Bahnschrift", "Segoe UI Variable Text"


@dataclass(frozen=True)
class Colors:
    window: str
    surface: str
    text: str
    muted: str
    line: str
    agent: str
    on_agent: str
    tint: str
    ask: str = "#FFB224"
    on_ask: str = "#2B1B00"


LIGHT = Colors("#F3F5F7", "#FFFFFF", "#1B1B1B", "#5A626C", "#CDD3DA", "#B8125F", "#FFFFFF", "#FBE6F0")
DARK = Colors("#202326", "#2C3034", "#F4F4F4", "#AEB5BD", "#4A5057", "#FF6BA8", "#2A0013", "#4B2236")


def colors() -> Colors:
    dark = QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    return DARK if dark else LIGHT


def sign(size: int, weight: QFont.Weight = QFont.Weight.DemiBold) -> QFont:
    f = QFont([SIGN, "Segoe UI"])
    f.setPixelSize(size)
    f.setWeight(weight)
    return f


def style() -> str:
    c = colors()
    return f"""
    * {{ font-family: "{BODY}", "Segoe UI"; font-size: 14px; color: {c.text}; }}
    QWidget#window {{ background: {c.window}; }}
    QLabel {{ background: transparent; }}
    QLabel#title {{ font-family: {SIGN}; font-size: 24px; font-weight: 600; }}
    QLabel#heading {{ font-family: {SIGN}; font-size: 16px; font-weight: 600; }}
    QLabel#muted, QLabel#muted a {{ color: {c.muted}; font-size: 13px; }}
    QLabel#problem {{ background: {c.ask}; color: {c.on_ask}; padding: 8px 10px; border-radius: 4px; font-size: 13px; }}
    QPlainTextEdit, QLineEdit, QComboBox {{
        background: {c.surface}; border: 1px solid {c.line}; border-radius: 4px; padding: 7px 9px;
        selection-background-color: {c.agent}; selection-color: {c.on_agent};
    }}
    QPlainTextEdit:focus, QLineEdit:focus, QComboBox:focus {{ border: 2px solid {c.agent}; padding: 6px 8px; }}
    QComboBox::drop-down {{ border: 0; width: 30px; }}
    QComboBox::down-arrow {{ image: url({_picture("down", c.muted)}); width: 14px; height: 14px; }}
    QComboBox QAbstractItemView {{ background: {c.surface}; border: 1px solid {c.line}; selection-background-color: {c.tint};
        selection-color: {c.text}; }}
    QPushButton {{
        background: {c.surface}; border: 1px solid {c.line}; border-radius: 4px; padding: 7px 16px; min-height: 18px;
    }}
    QPushButton:hover {{ border-color: {c.muted}; }}
    QPushButton:pressed {{ background: {c.window}; }}
    QPushButton:focus {{ border: 2px solid {c.agent}; padding: 6px 15px; }}
    QPushButton:disabled {{ color: {c.muted}; border-color: {c.line}; }}
    QPushButton#primary {{ background: {c.agent}; color: {c.on_agent}; border: 1px solid {c.agent}; font-weight: 600; }}
    QPushButton#primary:hover {{ background: {QColor(c.agent).darker(112).name()}; }}
    QPushButton#primary:focus {{ border: 2px solid {c.text}; }}
    QPushButton#primary:disabled {{ background: {c.line}; border-color: {c.line}; color: {c.muted}; }}
    QPushButton#link {{ background: transparent; border: 0; padding: 4px 2px; color: {c.agent}; text-decoration: underline; }}
    QPushButton#link:focus {{ border: 2px solid {c.agent}; border-radius: 4px; padding: 2px 0; }}
    QPushButton#mode {{ border-radius: 0; padding: 7px 0; margin: 0; }}
    QPushButton#mode[edge="left"] {{ border-top-left-radius: 4px; border-bottom-left-radius: 4px; }}
    QPushButton#mode[edge="right"] {{ border-top-right-radius: 4px; border-bottom-right-radius: 4px; }}
    QPushButton#mode:checked {{ background: {c.tint}; border: 2px solid {c.agent}; padding: 6px 0; font-weight: 600; }}
    QRadioButton, QCheckBox {{ spacing: 9px; background: transparent; }}
    QRadioButton::indicator, QCheckBox::indicator {{
        width: 16px; height: 16px; border: 1px solid {c.muted}; background: {c.surface};
    }}
    QRadioButton::indicator {{ border-radius: 9px; }}
    QCheckBox::indicator {{ border-radius: 3px; }}
    QRadioButton::indicator:checked {{ border: 5px solid {c.agent}; width: 8px; height: 8px; }}
    QCheckBox::indicator:checked {{ background: {c.agent}; border-color: {c.agent}; image: url({_picture("check", c.on_agent)}); }}
    QRadioButton:focus, QCheckBox:focus {{ text-decoration: underline; }}
    QProgressBar {{ background: {c.line}; border: 0; border-radius: 2px; max-height: 4px; min-height: 4px; }}
    QProgressBar::chunk {{ background: {c.agent}; border-radius: 2px; }}
    QFrame#rule {{ background: {c.line}; max-height: 1px; min-height: 1px; border: 0; }}
    QScrollArea {{ border: 0; background: transparent; }}
    QMenu {{ background: {c.surface}; border: 1px solid {c.line}; padding: 4px; }}
    QMenu::item {{ padding: 6px 28px 6px 12px; border-radius: 3px; }}
    QMenu::item:selected {{ background: {c.tint}; }}
    QMenu::item:disabled {{ color: {c.muted}; }}
    QMenu::separator {{ height: 1px; background: {c.line}; margin: 4px 8px; }}
    QToolTip {{ background: {c.surface}; color: {c.text}; border: 1px solid {c.line}; }}
    """


_marks: dict[str, str] = {}


_LINES = {"check": ((8, 17), (14, 23), (25, 10)), "down": ((7, 12), (16, 21), (25, 12))}


def _picture(name: str, color: str) -> str:
    """Style sheets take a picture only from a file."""
    key = name + color.strip("#")
    if key not in _marks:
        from freefall.home import home

        pm = QPixmap(32, 32)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(color), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPolyline([QPointF(x, y) for x, y in _LINES[name]])
        p.end()
        folder = home() / "ui"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{key}.png"
        pm.save(str(path))
        _marks[key] = path.as_posix()
    return _marks[key]


def pointer_path(size: float) -> QPainterPath:
    """The agent's arrow, its tip at 0,0."""
    path = QPainterPath()
    for i, (x, y) in enumerate(((0, 0), (0.94, 0.42), (0.55, 0.55), (0.42, 0.94))):
        point = QPointF(x * size, y * size)
        path.moveTo(point) if i == 0 else path.lineTo(point)
    path.closeSubpath()
    return path


def draw_pointer(p: QPainter, at: QPointF, size: float, fill: str, *, hollow: bool = False) -> None:
    """White around it, so it stands out on any app."""
    p.save()
    p.translate(at)
    path = pointer_path(size)
    join = (Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(QPen(QColor("white"), size * 0.24, *join))
    p.setBrush(QColor("white"))
    p.drawPath(path)
    p.setPen(QPen(QColor(fill), size * 0.1, *join))
    p.setBrush(QColor("white") if hollow else QColor(fill))
    p.drawPath(path)
    p.restore()


def icon(*, needs_you: bool = False, busy: bool = False) -> QIcon:
    out = QIcon()
    for px in (16, 20, 24, 32, 48, 64, 256):
        pm = QPixmap(px, px)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        draw_pointer(p, QPointF(px * 0.11, px * 0.11), px * 0.86, LIGHT.agent)
        if needs_you or busy:
            r = px * 0.22
            p.setPen(QPen(QColor("white"), px * 0.06))
            p.setBrush(QColor(LIGHT.ask if needs_you else LIGHT.agent))
            p.drawEllipse(QRectF(px - 2 * r - px * 0.03, px - 2 * r - px * 0.03, 2 * r, 2 * r))
        p.end()
        out.addPixmap(pm)
    return out


# ---------------------------------------------------------------------- native window details
def on_windows() -> bool:
    return QGuiApplication.platformName() == "windows"


def hide_from_capture(widget: QWidget) -> bool:
    """Leave this window out of every screenshot, ours included."""
    if not on_windows():
        return True
    return bool(ctypes.windll.user32.SetWindowDisplayAffinity(ctypes.c_void_p(int(widget.winId())), 0x11))


def round_corners(widget: QWidget) -> None:
    if on_windows():
        value = ctypes.c_int(2)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(int(widget.winId())), 33, ctypes.byref(value), 4
        )


def animations_on() -> bool:
    """Windows' own "Animation effects" setting."""
    on = ctypes.c_int(1)
    ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)
    return bool(on.value)
