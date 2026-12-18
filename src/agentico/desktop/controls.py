"""Reads an app's controls through UI Automation, the interface Windows has
for screen readers: what each one is, its name, its state and where it is.

Password fields are found only to be painted over; they are never listed and
their text is never asked for. Use a Reader from one thread.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from typing import Any

import comtypes
import comtypes.client

from .capture import Shot
from .win32 import user32
from .windows import App, Rect, Window, app_windows

comtypes.client.GetModule("UIAutomationCore.dll")
from comtypes.gen import UIAutomationClient as U  # noqa: E402

ROLES = {
    50000: "button", 50002: "checkbox", 50003: "combobox", 50004: "field", 50005: "link", 50006: "image",
    50007: "cell", 50011: "menuitem", 50013: "radio", 50015: "slider", 50016: "field", 50019: "tab", 50020: "text",
    50024: "row", 50029: "cell", 50030: "document", 50031: "button", 50035: "cell",
}  # fmt: skip
PASSIVE = ("text", "image")
NO_VALUE = ("text", "button", "link", "document")  # nothing useful, or the page's address or whole text
MAX_TEXT = 200
MAX_ELEMENTS = 150  # what the engine takes
_TRIES = 5
_NOT_AVAILABLE = -2147220991  # UIA_E_ELEMENTNOTAVAILABLE
MAX_READ = 1500  # a page with more is cut, and the model is told

_CACHED = (
    U.UIA_ControlTypePropertyId, U.UIA_NamePropertyId, U.UIA_AutomationIdPropertyId, U.UIA_IsPasswordPropertyId,
    U.UIA_IsEnabledPropertyId, U.UIA_BoundingRectanglePropertyId, U.UIA_HelpTextPropertyId,
    U.UIA_ValueValuePropertyId, U.UIA_ToggleToggleStatePropertyId, U.UIA_SelectionItemIsSelectedPropertyId,
    U.UIA_AriaRolePropertyId, U.UIA_AriaPropertiesPropertyId, U.UIA_ClassNamePropertyId,
)  # fmt: skip
# The address bars of Opera, and of Chrome, Edge and Brave.
_ADDRESS_BARS = ("AddressBarView", "AddressTextfieldView", "OmniboxViewViews")
_SEARCH_LANDMARK = 80004


@dataclass(frozen=True)
class Control:
    role: str
    name: str
    rect: Rect
    enabled: bool = True
    value: str = ""
    id: str = ""
    help: str = ""
    ancestor: str = ""
    dialog: str = ""
    layer: str = ""
    hwnd: int = 0  # the top-level window it is in
    search: bool = False  # Enter in it searches or opens a page; it sends nothing
    element: Any = field(default=None, repr=False, compare=False)

    @property
    def center(self) -> tuple[float, float]:
        return (self.rect[0] + self.rect[2]) / 2, (self.rect[1] + self.rect[3]) / 2

    @property
    def engine_role(self) -> str:
        """The engine knows a real search field by the role the Mac gives it."""
        return "AXSearchField" if self.search else self.role


@dataclass(frozen=True)
class Reading:
    controls: list[Control]
    passwords: list[Rect]
    truncated: bool = False
    failed: bool = False  # it kept changing while it was read: its password fields are unknown too


def _inside(a: Rect, b: Rect) -> bool:
    return a[0] >= b[0] - 1 and a[1] >= b[1] - 1 and a[2] <= b[2] + 1 and a[3] <= b[3] + 1


class Reader:
    def __init__(self) -> None:
        try:
            comtypes.CoInitializeEx(0)  # multithreaded, what UI Automation clients should use
        except OSError:
            pass  # this thread has a mode already (the tests' main thread); that works too
        self.uia = comtypes.client.CreateObject(U.CUIAutomation8, interface=U.IUIAutomation2)
        # An app that does not answer costs this much, not the default minute.
        self.uia.ConnectionTimeout = 2000
        self.uia.TransactionTimeout = 3000
        self.request = self.uia.CreateCacheRequest()
        for prop in _CACHED:
            self.request.AddProperty(prop)
        types = None
        for t in ROLES:
            one = self.uia.CreatePropertyCondition(U.UIA_ControlTypePropertyId, t)
            types = one if types is None else self.uia.CreateOrCondition(types, one)
        shown = self.uia.CreatePropertyCondition(U.UIA_IsOffscreenPropertyId, False)
        password = self.uia.CreatePropertyCondition(U.UIA_IsPasswordPropertyId, True)
        self._wanted = self.uia.CreateOrCondition(password, self.uia.CreateAndCondition(types, shown))
        self._password = password
        self._scrolls = self.uia.CreatePropertyCondition(U.UIA_IsScrollPatternAvailablePropertyId, True)

    # ------------------------------------------------------------------ reading
    def read(self, app: App) -> Reading:
        """Everything in the app's visible windows, what is on top first."""
        found: list[Control] = []
        passwords: list[Rect] = []
        truncated = failed = False
        for win in app_windows(app):
            for attempt in range(_TRIES):
                some, secret = [], []
                try:
                    truncated |= self._window(win, some, secret)
                except (comtypes.COMError, OSError) as exc:
                    if getattr(exc, "hresult", 0) != _NOT_AVAILABLE or not user32.IsWindow(win.hwnd):
                        break  # it closed, or does not answer
                    if attempt == _TRIES - 1:
                        failed = True
                    time.sleep(0.1)  # the page changed while it was read
                else:
                    found += some
                    passwords += secret
                    break
        kept = [c for c in found if not any(_inside(c.rect, p) for p in passwords)]
        kept.sort(key=lambda c: (not c.layer, c.role in PASSIVE, not c.enabled))  # stable: screen order stays
        return Reading(kept, passwords, truncated, failed)

    def _window(self, win: Window, found: list[Control], passwords: list[Rect]) -> bool:
        root = self.uia.ElementFromHandle(win.hwnd)
        layer = self._layer(root, win)
        everything = root.FindAllBuildCache(U.TreeScope_Descendants, self._wanted, self.request)
        usable = bool(user32.IsWindowEnabled(win.hwnd))  # off while a dialog waits in front of it
        texts = [win.title]
        here: list[Control] = []
        for i in range(min(everything.Length, MAX_READ)):
            c = self._control(everything.GetElement(i), win.hwnd)
            if isinstance(c, tuple):
                passwords.append(c)
            elif c is not None:
                here.append(c if usable else replace(c, enabled=False))
                if c.role == "text":
                    texts.append(c.name)
        if layer:
            about = " ".join(texts).strip()[:MAX_TEXT] if layer == "dialog" else ""
            here = [replace(c, layer=layer, dialog=about) for c in here]
        found += here
        return everything.Length > MAX_READ

    def _layer(self, root, win: Window) -> str:
        if win.cls == "#32768":
            return "menu"
        if win.cls == "#32770":
            return "dialog"
        try:
            p = root.GetCurrentPattern(U.UIA_WindowPatternId)
            if p and p.QueryInterface(U.IUIAutomationWindowPattern).CurrentIsModal:
                return "dialog"
        except comtypes.COMError:
            pass
        return ""

    def _control(self, e, hwnd: int) -> Control | Rect | None:
        """A Control; the rectangle alone for a password field; None for
        something that is not worth listing."""
        r = e.CachedBoundingRectangle
        rect = (r.left, r.top, r.right, r.bottom)
        if e.CachedIsPassword:
            return rect
        role = ROLES.get(e.CachedControlType)
        if role is None or rect[2] <= rect[0] or rect[3] <= rect[1]:
            return None
        name = _text(e.CachedName)
        if role in PASSIVE and not name:
            return None
        value = "" if role in NO_VALUE else _text(_cached(e, U.UIA_ValueValuePropertyId))
        toggled = _cached(e, U.UIA_ToggleToggleStatePropertyId)
        if role == "checkbox" or (role == "button" and toggled == 1):
            value = {0: "off", 1: "on", 2: "mixed"}.get(toggled, value)
        elif role in ("radio", "tab", "row", "cell") and _cached(e, U.UIA_SelectionItemIsSelectedPropertyId) is True:
            value = "selected"
        help_ = _text(e.CachedHelpText)
        ancestor = "" if name or help_ or role in PASSIVE else self._named_ancestor(e)
        enabled = bool(e.CachedIsEnabled)
        search = role in ("field", "combobox") and self._is_search(e, role)
        return Control(
            role, name, rect, enabled, value, _text(e.CachedAutomationId), help_, ancestor, hwnd=hwnd, search=search, element=e
        )  # fmt: skip

    def _is_search(self, e, role: str) -> bool:
        """What the page or browser declares, never what the field is called:
        "Search notes" may be a field of any form."""
        if e.CachedClassName in _ADDRESS_BARS or e.CachedAriaRole == "searchbox":
            return True
        if not e.CachedAriaRole or role == "field" and "multiline=true" in (e.CachedAriaProperties or ""):
            return False
        walker = self.uia.ControlViewWalker
        try:
            for _ in range(4):
                e = walker.GetParentElement(e)
                if not e:
                    return False
                if e.GetCurrentPropertyValue(U.UIA_LandmarkTypePropertyId) == _SEARCH_LANDMARK:
                    return True
        except comtypes.COMError:
            pass
        return False

    def _named_ancestor(self, e) -> str:
        """What an unnamed control is in, so the safety check has a name."""
        walker = self.uia.ControlViewWalker
        try:
            for _ in range(4):
                e = walker.GetParentElement(e)
                if not e or e.CurrentControlType == U.UIA_WindowControlTypeId:
                    return ""
                if name := _text(e.CurrentName):
                    return name
        except comtypes.COMError:
            pass
        return ""

    # ------------------------------------------------------------------ before acting
    def again(self, c: Control) -> Control | None:
        """The same control as it is now. None: gone, or no longer the same."""
        try:
            now = self._control(c.element.BuildUpdatedCache(self.request), c.hwnd)
        except (comtypes.COMError, OSError):
            return None
        if not isinstance(now, Control) or (now.role, now.name, now.id) != (c.role, c.name, c.id):
            return None
        if any(abs(a - b) > 1 for a, b in zip(now.rect, c.rect, strict=True)):
            return None
        return now if user32.IsWindowEnabled(c.hwnd) else replace(now, enabled=False)

    def focused(self, app: App) -> Control | Rect | None:
        """What has the keyboard in this app; a bare rectangle is a password
        field; None when the keyboard is elsewhere."""
        try:
            e = self.uia.GetFocusedElementBuildCache(self.request)
            return self._control(e, 0) if e and e.CurrentProcessId == app.pid else None
        except (comtypes.COMError, OSError, ValueError):
            return None

    def pages(self, app: App) -> list[tuple[str, Rect]]:
        """The web pages shown in the app's front window that have an address."""
        pages = self.uia.CreatePropertyCondition(U.UIA_ControlTypePropertyId, U.UIA_DocumentControlTypeId)
        out = []
        for win in app_windows(app)[:1]:
            try:
                found = self.uia.ElementFromHandle(win.hwnd).FindAllBuildCache(U.TreeScope_Descendants, pages, self.request)
                for e in (found.GetElement(i) for i in range(found.Length)):
                    address, r = str(_cached(e, U.UIA_ValueValuePropertyId) or ""), e.CachedBoundingRectangle
                    if address.startswith("http"):
                        out.append((address, (r.left, r.top, r.right, r.bottom)))
            except (comtypes.COMError, OSError, ValueError):
                continue
        return out

    def passwords(self, hwnd: int) -> list[Rect]:
        """Where a window's password fields are."""
        try:
            found = self.uia.ElementFromHandle(hwnd).FindAllBuildCache(
                U.TreeScope_Descendants, self._password, self.request
            )
            boxes = [found.GetElement(i).CachedBoundingRectangle for i in range(min(found.Length, 50))]
        except (comtypes.COMError, OSError, ValueError):
            return []  # closing, or does not answer
        return [(r.left, r.top, r.right, r.bottom) for r in boxes if r.right > r.left]

    def scrollable(self, hwnd: int) -> list[tuple[Any, Rect]]:
        """The panes of a window that can scroll."""
        found = self.uia.ElementFromHandle(hwnd).FindAllBuildCache(U.TreeScope_Subtree, self._scrolls, self.request)
        out = []
        for i in range(min(found.Length, 100)):
            e = found.GetElement(i)
            r = e.CachedBoundingRectangle
            out.append((e, (r.left, r.top, r.right, r.bottom)))
        return out


def at(reading: Reading, hwnd: int, x: float, y: float) -> Control | None:
    """The smallest usable control of that window at a point."""
    hits = [
        c for c in reading.controls
        if c.hwnd == hwnd and c.role not in PASSIVE and c.rect[0] <= x < c.rect[2] and c.rect[1] <= y < c.rect[3]
    ]  # fmt: skip
    return min(hits, key=lambda c: (c.rect[2] - c.rect[0]) * (c.rect[3] - c.rect[1]), default=None)


def _text(v: Any) -> str:
    return " ".join(v.split())[:MAX_TEXT] if isinstance(v, str) else ""


def _cached(e, prop) -> Any:
    try:
        return e.GetCachedPropertyValue(prop)
    except comtypes.COMError:
        return None


def table(reading: Reading, shot: Shot) -> tuple[list[dict], dict[int, Control]]:
    """The controls inside the picture as the engine takes them, in the
    picture's pixels, and which number is which control."""
    out: list[dict] = []
    refs: dict[int, Control] = {}
    left, top, right, bottom = shot.region
    for c in reading.controls:
        cx, cy = c.center
        if not (left <= cx < right and top <= cy < bottom):
            continue
        x0, y0, x1, y1 = (round(v) for v in shot.to_shot(c.rect))
        n = len(out) + 1
        el = {"n": n, "role": c.engine_role, "x": x0, "y": y0, "w": max(1, x1 - x0), "h": max(1, y1 - y0)}
        for key, value in (
            ("title", c.name), ("id", c.id), ("value", c.value), ("help", c.help), ("ancestor", c.ancestor),
            ("dialog", c.dialog), ("layer", c.layer),
        ):  # fmt: skip
            if value:
                el[key] = value
        if not c.enabled:
            el["enabled"] = False
        out.append(el)
        refs[n] = c
        if n == MAX_ELEMENTS:
            break
    return out, refs
