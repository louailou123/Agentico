"""The real desktop behind `session.Desktop`. Use from one thread only."""

from __future__ import annotations

import os
import time

import comtypes

from . import Refused, capture, controls, launch, windows
from .background import Background
from .controls import Control, Reading
from .drive import Drive
from .win32 import user32
from .windows import App, Rect

_OTHERS_EVERY_S = 3.0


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
                self._reading = self.reader.read(app) if app else Reading([], [])
                self._acted = False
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
        out = {"role": c.role, "title": c.name or c.help or c.ancestor}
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
        try:
            return actor.run(cmd, app, reading, control, mapping, stop, visible_only=visible_only)
        except comtypes.COMError as exc:
            # The app closed or changed under us, or it runs as administrator.
            raise Refused("stale_target") from exc
        except OSError as exc:
            raise Refused(f"failed: {exc.strerror or exc}") from exc

    def _front_for_drive(self, app: App) -> None:
        """The request was typed in our own panel: give the app its keyboard back."""
        hwnd = user32.GetForegroundWindow()
        if not windows.in_front(app) and (not hwnd or windows.pid_of(hwnd) == os.getpid()):
            windows.bring_to_front(app)

    def open(self, name: str, front: bool) -> launch.Opened:
        self._acted = True
        self.background.release()
        return launch.open_target(name, front)

    def reveal(self, app: App) -> None:
        """Show what was opened behind the user's window, but never pull that
        window away from somebody who is typing or clicking in it."""
        if windows.in_front(app) or not windows.still_running(app):
            return
        if windows.idle_seconds() < 1.5 or not windows.bring_to_front(app):
            windows.flash(app)

    def release(self) -> list[str]:
        self.background.release()
        return self.drive.release()

