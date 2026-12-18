"""The real desktop behind `session.Desktop`. Use from one thread only."""

from __future__ import annotations

import os
import time
from dataclasses import replace
from threading import Event
from urllib.parse import urlsplit

import comtypes

from . import Refused, capture, controls, launch, windows
from .background import Background, is_under
from .controls import Control, Reading
from .drive import Drive
from .win32 import user32
from .windows import App, Rect

_OTHERS_EVERY_S = 3.0
_PAGE_S = 15.0
_LINK_S = 4.0
_IDLE_S = 1.5  # without a key or the mouse: the user waits or reads


class RealDesktop:
    def __init__(self, drive_backend=None) -> None:
        self.reader = controls.Reader()
        self.background = Background(self.reader)
        self.drive = Drive(self.reader, drive_backend)
        self._shot: capture.Shot | None = None
        self._reading: Reading | None = None
        self._read_for: App | None = None
        self._others: dict[int, tuple[float, list[Rect]]] = {}  # window -> (when read, password fields)
        self._acted = True

    def front_app(self) -> App | None:
        return windows.front_app()

    def running(self, app: App) -> bool:
        return windows.still_running(app)

    def pointer(self) -> tuple[int, int]:
        return windows.pointer()

    # ------------------------------------------------------------------ looking
    def look(self, app: App | None, share: str, mode: str):
        from ..session import Look

        if app is not None and not windows.still_running(app):
            app = None
        if app is None and share == "app":
            return None
        if app != self._read_for:
            self._shot = self._reading = None
            self._read_for = app
        # In Background the app may be behind the user's window, where a
        # picture of the screen would not show what the actions did.
        alone = share == "screen" and mode == "background" and app is not None and windows.covered(app)
        if alone and capture.app_only(app, []) is None:
            alone = False
        kind = "app" if alone else share
        masks = list(self._reading.passwords) if self._reading else []
        if kind == "screen":
            masks += self._other_passwords(app)
        for turn in range(8):
            if turn > 1:
                time.sleep(0.1)  # the window is still opening or moving
            at = time.monotonic()
            shot = self._picture(app, kind, masks)
            if shot is None:
                return None
            same = self._shot is not None and (shot.jpeg, shot.region) == (self._shot.jpeg, self._shot.region)
            if not same or self._acted or self._reading is None:
                before, self._reading = self._reading, self.reader.read(app) if app else Reading([], [])
                self._acted = self._reading.failed  # then read it again next time
                if self._reading.failed:
                    if before is None:
                        self._reading = None
                        continue  # where its password fields are is not known yet
                    self._reading = replace(self._reading, passwords=before.passwords)
            # The fields are read after the picture was taken: one that
            # appeared in between is painted over before anything is sent.
            missing = [p for p in self._reading.passwords if p not in masks]
            if not missing:
                break
            masks += missing
        else:
            return None  # a password field that keeps moving: no picture is better than that one
        self._shot = shot
        table, refs = controls.table(self._reading, shot)
        return Look(
            shot, table, refs, self._reading, at, self._focus(app, mode), self._front(app, share, mode),
            self._reading.truncated, alone,
        )  # fmt: skip

    def _picture(self, app: App | None, share: str, masks: list[Rect]) -> capture.Shot | None:
        if share == "app":
            return capture.app_only(app, masks)
        return capture.screen(windows.monitor_of(app).rect, masks)

    def _other_passwords(self, app: App | None) -> list[Rect]:
        """Password fields of the other windows on the screen. Looking for
        them takes time, so each window is read again only every few seconds
        or when it moved."""
        now, out, seen = time.monotonic(), [], {}
        for win in windows.visible_windows():
            if app is not None and windows.pid_of(win.hwnd) == app.pid or windows.pid_of(win.hwnd) == os.getpid():
                continue
            key = hash((win.hwnd, win.rect, win.title))
            when, rects = self._others.get(key, (0.0, []))
            if now - when > _OTHERS_EVERY_S:
                when, rects = now, self.reader.passwords(win.hwnd)
            seen[key] = (when, rects)
            out += rects
        self._others = seen
        return out

    def _focus(self, app: App | None, mode: str) -> dict | None:
        if app is None:
            return None
        c = None
        if mode == "background":  # what Return would press there
            c = self.background.field or self.background.calculator(app, self._reading).get("=")
        c = c or self.reader.focused(app)
        if not isinstance(c, Control):
            return None
        out = {"role": c.engine_role, "title": c.name or c.help or c.ancestor}
        if c.dialog:
            out["context"] = c.dialog
        return out

    def _front(self, app: App | None, share: str, mode: str) -> str | None:
        """The app that keys go to."""
        if app is None:
            return None
        if mode != "drive" or windows.in_front(app):
            return app.name
        other = windows.front_app() if share == "screen" else None
        return other.name if other else None

    # ------------------------------------------------------------------ acting
    def act(self, mode, cmd, app, look, control, mapping, stop, visible_only) -> str:
        reading = look.reading if look else Reading([], [])
        self._acted = True
        actor = self.drive if mode == "drive" else self.background
        if mode == "drive":
            self._front_for_drive(app)
        before = self._addresses(app) if _is_link(cmd, app, reading, control, mapping) else []
        try:
            via = actor.run(cmd, app, reading, control, mapping, stop, visible_only=visible_only)
        except comtypes.COMError as exc:
            # The app closed or changed under us, or it runs as administrator.
            raise Refused("stale_target") from exc
        except OSError as exc:
            raise Refused(f"failed: {exc.strerror or exc}") from exc
        if before:
            self._wait_for_next_page(app, before, stop)
        return via

    def _addresses(self, app: App) -> list[str]:
        return [address for address, _ in self.reader.pages(app)]

    def _wait_for_next_page(self, app: App, before: list[str], stop: Event) -> None:
        """A site may take seconds to follow a link. Seeing the old page
        meanwhile, the model would press the link again."""
        end = time.monotonic() + _LINK_S
        while time.monotonic() < end and not stop.wait(0.15):
            now = self._addresses(app)
            if now and now != before:
                return self._wait_for_page(app, now[0], stop)

    def _front_for_drive(self, app: App) -> None:
        """The request was typed in our own panel: give the app its keyboard back."""
        hwnd = user32.GetForegroundWindow()
        if not windows.in_front(app) and (not hwnd or windows.pid_of(hwnd) == os.getpid()):
            windows.bring_to_front(app)

    def open(self, name: str, front: bool, stop: Event | None = None) -> launch.Opened:
        """In Background the app comes forward only if the user is not busy
        in another window: covered browsers stop drawing their pages, and
        people like to see what they asked for."""
        self._acted = True
        self.background.release()
        if not front and windows.idle_seconds() >= _IDLE_S:
            front = None
        opened = launch.open_target(name, front)
        if opened.kind == "url" and opened.app:
            self._wait_for_page(opened.app, name, stop or Event())
        return opened

    def _wait_for_page(self, app: App, link: str, stop: Event) -> None:
        """Until there is something on the page and it stopped growing. A
        browser that was covered all along draws and lists nothing of it, so
        it comes forward as soon as the user pauses."""
        host = (urlsplit(link).hostname or "").removeprefix("www.")
        start, last, same = time.monotonic(), 0, 0
        shown = windows.in_front(app)  # once is enough: the user may have gone back to their window
        while (passed := time.monotonic() - start) < _PAGE_S and not stop.is_set():
            if not shown and windows.idle_seconds() >= _IDLE_S:
                shown = windows.bring_to_front(app)
            # At first the browser may still show the page it was on.
            rects = [r for a, r in self.reader.pages(app) if host in (urlsplit(a).hostname or "") or passed > 5]
            count = 0
            if rects:
                inside = [c for c in self.reader.read(app).controls if c.role != "document"]
                count = sum(any(is_under(c.rect, [r]) for r in rects) for c in inside)
            enough = count >= 3 or count and passed > 6  # some pages hold a single line
            same = same + 1 if enough and abs(count - last) <= count * 0.03 else 0
            if same == 2:
                return
            last = count
            stop.wait(0.35)

    def reveal(self, app: App) -> None:
        """Show what was opened behind the user's window, but never pull that
        window away from somebody who is typing or clicking in it."""
        if windows.in_front(app) or not windows.still_running(app):
            return
        if windows.idle_seconds() < _IDLE_S or not windows.bring_to_front(app):
            windows.flash(app)

    def release(self) -> list[str]:
        self.background.release()
        return self.drive.release()


def _is_link(cmd, app: App, reading: Reading, control: Control | None, mapping) -> bool:
    if cmd.verb == "click" and mapping is not None:
        x, y = mapping.to_global(cmd.args["x"], cmd.args["y"])
        win = windows.app_window_at(app, x, y)
        control = controls.at(reading, win.hwnd, x, y) if win else None
    elif cmd.verb != "el_press":
        return False
    return control is not None and control.role == "link"
