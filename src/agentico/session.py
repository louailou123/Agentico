"""One session with the engine: what is sent, what is run, what stops it.

No Windows calls and no user interface here. The desktop is reached through
the `Desktop` methods, always on one thread of their own, and everything the
user should see goes out through `notify(kind, **data)`:

    state(state)            idle | thinking | working | waiting
    acting(x, y, label)     where it acts, or would act, in screen pixels
    ink(shape, points, label)   Guide's drawings: circle, arrow, box, clear
    say(text)  task(title, state, note)  problem(text)
    confirm(id, summary, seconds)  confirm_gone(id)
"""

from __future__ import annotations

import asyncio
import json
import logging
import struct
import time
import uuid
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from threading import Event
from typing import Any, Protocol

from freefall.act.mapping import Mapping
from freefall.commands import Rejected, parse_line

from . import __version__
from .desktop import Refused
from .desktop.capture import Shot
from .desktop.controls import Control, Reading
from .desktop.launch import Opened
from .desktop.windows import App

MODES = ("dry-run", "background", "drive", "guide")
FRAME_EVERY_S = 0.25
HEARTBEAT_S = 2.0
MIN_TALK_S = 0.3
QUIET = {"say", "done", "note", "task", "inspect"}  # nothing to do here: the engine shows them another way
SHOW = {"point_at", "el_point", "circle", "el_circle", "arrow", "highlight", "el_highlight", "clear"}
STATES = {
    "Listening": "idle", "Paused": "idle", "Thinking": "thinking", "Working": "working", "Waiting for you": "waiting",
}  # fmt: skip
log = logging.getLogger("agentico")
_IN_DRIVE = "Allow Drive in Settings, choose Drive and ask again."
WHY = {
    "background_keys": f"This needed a real key press, which Background mode cannot do in that app. {_IN_DRIVE}",
    "background_focus": f"The app did not take the text or click from Background mode. {_IN_DRIVE}",
    "background_no_field": "I found no text box to type into.",
    "app_refuses_input": "Windows does not let me use that app. It may be running as administrator.",
    "app_not_responding": "The app did not answer.",
    "app_not_in_front": "I could not bring the app to the front.",
    "open_not_found": "I found no app or folder with that name.",
    "open_no_window": "The app started but showed no window.",
    "no_target_app": "There was no app to work in.",
    "off_target_app": "That is outside the one app you share. You can change this in Settings.",
    "off_target_window": "The place to click was not in the app I was working in.",
    "element_disabled": "The button I needed is switched off in the app.",
    "stale_target": "The app kept changing while I worked. Ask again.",
    "secure_field": "That is a password box, and I never fill those in.",
}
_HEADER = struct.Struct(">BdI")  # kind, time, sequence number


@dataclass(frozen=True)
class Look:
    """One look at the screen: the picture and the controls read with it."""

    shot: Shot
    table: list[dict]
    refs: dict[int, Control]
    reading: Reading
    captured: float  # time.monotonic()
    focus: dict | None  # {"role", "title"}: what typing and Return go to
    front: str | None  # the app keys go to
    truncated: bool = False
    alone: bool = False  # the picture shows only that app, which the user's window covers


@dataclass(frozen=True)
class Share:
    kind: str = "screen"  # screen | app
    app: App | None = None  # with "app": the only app that is ever shown


class Desktop(Protocol):
    def front_app(self) -> App | None: ...
    def running(self, app: App) -> bool: ...
    def look(self, app: App | None, share: str, mode: str) -> Look | None: ...
    def act(self, mode, cmd, app, look, control, mapping, stop, visible_only) -> str: ...
    def open(self, name: str, front: bool, stop: Event | None = None) -> Opened: ...
    def release(self) -> list[str]: ...
    def reveal(self, app: App) -> None: ...
    def pointer(self) -> tuple[int, int]: ...


class Session:
    def __init__(
        self, desktop: Desktop, send: Callable[[str | bytes], Awaitable[None]], notify: Callable[..., None], *,
        mode: str = "dry-run", share: Share = Share(), drive_allowed: bool = False,
        pool: ThreadPoolExecutor | None = None,
    ) -> None:  # fmt: skip
        self.desktop, self._send_raw, self.notify = desktop, send, notify
        self.mode, self.share, self.drive_allowed = mode, share, drive_allowed
        self._pool = pool or ThreadPoolExecutor(1, "desktop")
        self._own_pool = pool is None
        self._t0 = time.monotonic()
        self.app: App | None = share.app
        self.label = "Listening"
        self.state = "idle"
        self.asked_at = 0.0
        self.talking = False
        self._early_audio: list[bytes] | None = None  # held back until the press is long enough to count
        self._frame_seq = self._audio_seq = self._table_no = 0
        self._looks: OrderedDict[int, Look] = OrderedDict()  # by frame number, without old ones
        self._tables: OrderedDict[str, Look] = OrderedDict()
        self._last: Look | None = None
        self._last_sent = 0.0
        self._last_state: dict | None = None
        self._last_cmd = ""
        self._look_soon = asyncio.Event()
        self._looking = asyncio.Lock()
        self._camera: asyncio.Task | None = None
        self._queue: asyncio.Queue[dict] = asyncio.Queue()
        self._worker: asyncio.Task | None = None
        self._running: list[str] = []  # ids received and not answered
        self._stop = Event()
        self._stopped = False  # since a stop, until the engine has seen it
        self._seen_stop = asyncio.Event()
        self._questions: dict[str, asyncio.TimerHandle] = {}

    # ------------------------------------------------------------------ wire
    def now(self) -> float:
        return time.monotonic() - self._t0

    async def send(self, kind: str, **data: Any) -> None:
        event = {"type": kind, "id": "app_" + uuid.uuid4().hex, "ts": self.now(), "data": data}
        await self._send_raw(json.dumps(event, ensure_ascii=False))

    async def call(self, fn: Callable, *args: Any) -> Any:
        return await asyncio.get_running_loop().run_in_executor(self._pool, fn, *args)

    def create(self) -> dict:
        """What session.create says about us (the proof is added by the link)."""
        data = {
            "client": f"Agentico/{__version__}",
            "displays": [],
            "modes": [m for m in MODES if m != "drive" or self.drive_allowed],
            "mode": self.mode,
            "input_backend": "windows",
            "capabilities": ["ax.elements"],
            "drive_consent": self.drive_allowed,
            "capture": self.share.kind,
            "platform": "windows",
            "app_notes": False,
        }
        if self.share.kind == "app" and self.share.app:
            data["target_app"] = self.share.app.name[:200]
        return data

    # ------------------------------------------------------------------ requests
    @property
    def busy(self) -> bool:
        return self.label in ("Thinking", "Working", "Waiting for you") or self.asked_at > self._idle_since

    _idle_since = 0.0
    _hand_off_until = 0.0
    _opened: App | None = None  # in this task, in Background
    _refusal = ""  # why the last step was not done

    async def _prepare(self) -> bool:
        """Stop what runs, choose the app to work in, and look at it."""
        if self.busy:
            await self.stop("user-input")
        if self._stopped:
            try:
                async with asyncio.timeout(3):
                    await self._seen_stop.wait()
            except TimeoutError:
                pass
        self._stopped, self._stop, self._opened = False, Event(), None
        if self.share.kind == "screen":
            self.app = await self.call(self.desktop.front_app)
        self._last = self._last_state = None  # send this look whole
        if not await self._look():
            if self.share.kind == "app":
                name = self.app.name if self.app else "The app"
                self.notify("problem", text=f"{name} has no open window to look at.")
            else:
                self.notify("problem", text="Windows gave no picture of the screen. Try again in a moment.")
            return False
        return True

    async def _pointer(self) -> dict:
        """The user's pointer in the picture, for "click here"."""
        x, y = await self.call(self.desktop.pointer)
        at = self._mapping(self._last).to_shot(x, y) if self._last else None
        return {"pointer": {"x": at[0], "y": at[1]}} if at else {}

    async def ask(self, text: str) -> None:
        if not await self._prepare():
            return
        self.asked_at = time.monotonic()
        self._set_state("thinking")
        await self.send("input.text.append", text=text, **await self._pointer())
        self._start_camera()

    async def talk_start(self) -> None:
        self._early_audio = []
        self.talking = True
        if not await self._prepare():
            self.talking, self._early_audio = False, None
            return
        self._start_camera()

    async def audio(self, pcm: bytes) -> None:
        """Microphone sound, 24 kHz mono 16-bit. Nothing leaves before the
        keys were held long enough to mean it."""
        if not self.talking:
            return
        if self._early_audio is not None:
            self._early_audio.append(pcm)
            if sum(map(len, self._early_audio)) < MIN_TALK_S * 48000:
                return
            pcm, self._early_audio = b"".join(self._early_audio), None
        await self._send_audio(pcm)

    async def _send_audio(self, pcm: bytes) -> None:
        self._audio_seq += 1
        await self._send_raw(_HEADER.pack(2, self.now(), self._audio_seq) + pcm)

    async def talk_end(self, seconds: float) -> None:
        if not self.talking:
            return
        self.talking = False
        early, self._early_audio = self._early_audio, None
        if seconds < MIN_TALK_S:
            self.notify("problem", text="Hold the keys while you talk, then let go.")
            return
        if early:
            await self._send_audio(b"".join(early))
        self.asked_at = time.monotonic()
        self._set_state("thinking")
        await self.send("input.audio.end", **await self._pointer())

    # ------------------------------------------------------------------ looking
    def _start_camera(self) -> None:
        if self._camera is None or self._camera.done():
            self._camera = asyncio.create_task(self._watch())

    async def _watch(self) -> None:
        """Frames while there is something to see them for, none otherwise."""
        while self.busy or self.talking:
            self._look_soon.clear()
            try:
                async with asyncio.timeout(FRAME_EVERY_S):
                    await self._look_soon.wait()
                await asyncio.sleep(0.08)  # let the app show what the action did
            except TimeoutError:
                pass
            if not (self.busy or self.talking):
                break
            if not await self._look() and self.app and not await self.call(self.desktop.running, self.app):
                self.notify("problem", text=f"{self.app.name} was closed, so I stopped.")
                await self.stop("user-input")
                break

    async def _look(self) -> bool:
        """Send the picture and controls if they changed. False: no picture."""
        async with self._looking:
            if self.mode == "drive" and self.share.kind == "screen":
                self.app = await self.call(self.desktop.front_app) or self.app
            app, look = object(), None
            while app != self.app:  # another app may have opened while this waited its turn
                app = self.app
                look = await self.call(self.desktop.look, app, self.share.kind, self.mode)
            if look is None:
                return False
            last = self._last
            same = last is not None and last.shot.jpeg == look.shot.jpeg and last.shot.region == look.shot.region
            if not same or time.monotonic() - self._last_sent > HEARTBEAT_S:
                self._frame_seq += 1
                seq, shot = self._frame_seq, look.shot
                await self._send_raw(_HEADER.pack(1, self.now(), seq) + shot.jpeg)
                await self.send(
                    "media.frame.meta", seq=seq, width=shot.width, height=shot.height,
                    captured=look.captured - self._t0,
                )  # fmt: skip
                self._last_sent = time.monotonic()
                self._looks[seq] = look
                while len(self._looks) > 40:
                    self._looks.popitem(last=False)
            if last is None or last.table != look.table or last.shot.region != look.shot.region:
                self._table_no += 1
                table = f"t{self._table_no}"
                await self.send(
                    "ax.elements", table=table, frame_seq=self._frame_seq, frame=[look.shot.width, look.shot.height],
                    elements=look.table, truncated=look.truncated,
                )  # fmt: skip
            else:
                table = f"t{self._table_no}"
                if not same:
                    size = [look.shot.width, look.shot.height]
                    await self.send("ax.elements", table=table, frame_seq=self._frame_seq, frame=size, unchanged=True)
            self._tables[table] = look
            self._tables.move_to_end(table)
            while len(self._tables) > 12:
                self._tables.popitem(last=False)
            self._last = look
            await self._tell_state(look)
            return True

    async def _tell_state(self, look: Look) -> None:
        x, y = await self.call(self.desktop.pointer)
        state: dict = {"held": [], "pointer": {"x": x, "y": y}, "drive_consent": self.drive_allowed}
        # With one app shared, no other app's name is ever sent.
        state["frontmost_app"] = look.front
        if look.focus:
            state["ax_focus"] = {**look.focus, "after_cmd": self._last_cmd}
        if state != self._last_state:
            self._last_state = state
            await self.send("client.state", **state)

    @staticmethod
    def _mapping(look: Look) -> Mapping:
        return Mapping(look.shot.width, look.shot.height, *look.shot.origin_size)

    # ------------------------------------------------------------------ events
    async def handle(self, event: dict) -> None:
        d = event.get("data") or {}
        match event.get("type"):
            case "computer.label.updated":
                await self._labelled(d.get("label", ""))
            case "computer.commands":
                if self._worker is None or self._worker.done():
                    self._worker = asyncio.create_task(self._work())
                for item in d.get("cmds", []):
                    self._running.append(item["cmd_id"])
                    self._queue.put_nowait(item)
            case "computer.safety.started" if d.get("target"):
                look = self._looks.get(d.get("frame_seq"))
                if look:  # it flies there while the safety check still runs
                    x, y = self._mapping(look).to_global(d["target"]["x"], d["target"]["y"])
                    self.notify("acting", x=x, y=y, label="")
            case "confirm.request":
                key, seconds = d["confirm_id"], float(d.get("countdown_s") or 60)
                if self._stopped:
                    return
                timer = asyncio.get_running_loop().call_later(
                    seconds, lambda: asyncio.ensure_future(self.answer(key, False))
                )
                self._questions[key] = timer
                self.notify("confirm", id=key, summary=d.get("summary", ""), seconds=seconds)
            case "say":
                self.notify("say", text=d.get("text", ""))
            case "task.updated":
                if d.get("state") == "stopped":
                    self._stop_was_seen()
                note = (d.get("notes") or [""])[-1]
                self.notify("task", title=d.get("title", ""), state=d.get("state", ""), note=note)
                if d.get("state") == "done" and self._opened:
                    app, self._opened = self._opened, None
                    await self.call(self.desktop.reveal, app)  # it was opened behind the user's window
            case "error":
                if self.label not in ("Thinking", "Working", "Waiting for you"):
                    self._went_idle()  # the request never became a task; if it does after all, a label says so
                text = d.get("message") or "Something went wrong."
                if text == "Task stopped: command failed or denied" and self._refusal:
                    text = f"I stopped. {WHY.get(self._refusal, f'A step did not work ({self._refusal}).')}"
                self.notify("problem", text=text)

    async def _labelled(self, label: str) -> None:
        if label == "Paused":
            self._stop_was_seen()
        if label == self.label:
            return  # e.g. the first "Listening" of a connection, which can arrive after a request went out
        self.label = label
        if label in ("Listening", "Paused"):
            self._drop_queue()
            await self.call(self.desktop.release)
            self._went_idle()
        else:
            self._set_state(STATES.get(label, "working"))
            self._start_camera()

    def _went_idle(self) -> None:
        self._idle_since = time.monotonic()
        self._set_state("idle")

    def _set_state(self, state: str) -> None:
        if state != self.state:
            self.state = state
            self.notify("state", state=state)

    def _stop_was_seen(self) -> None:
        self._seen_stop.set()

    # ------------------------------------------------------------------ commands
    def _drop_queue(self) -> list[str]:
        dropped = self._running[:]
        while not self._queue.empty():
            self._queue.get_nowait()
        return dropped

    async def _work(self) -> None:
        while True:
            item = await self._queue.get()
            cmd_id, result = item["cmd_id"], {}
            try:
                result = {"ok": True, "observed": await self._run(item)}
                self._refusal = ""
            except Refused as exc:
                result = {"ok": False, "error": exc.code}
                self._refusal = exc.code
                log.warning("step not done: %s: %s", item["line"].split(" ", 1)[0], exc.code)
            except Exception as exc:  # a bug or a Windows error must not leave the engine waiting
                result = {"ok": False, "error": f"failed: {type(exc).__name__}"}
                self.notify("problem", text=f"That step failed ({type(exc).__name__}: {exc})"[:200])
            if cmd_id in self._running:
                self._running.remove(cmd_id)
            self._last_cmd = cmd_id
            self._look_soon.set()
            await self.send("computer.command.results", results=[{"cmd_id": cmd_id, "at": self.now(), **result}])

    async def _run(self, item: dict) -> dict:
        if self._stopped or self._stop.is_set():
            raise Refused("stopped")
        if item.get("mode") != self.mode:
            raise Refused("mode_unavailable")
        look = self._looks.get(item.get("frame_seq")) or self._last
        element, control, table = item.get("element"), None, None
        if element:
            seen = self._tables.get(element.get("table"))
            control = seen.refs.get(element.get("n")) if seen else None
            if control is None:
                raise Refused("stale_target")
            table = _Table(element["table"], seen)
        size = (look.shot.width, look.shot.height) if look else (None, None)
        cmd = parse_line(item["line"], width=size[0], height=size[1], elements=table)
        if cmd is None or isinstance(cmd, Rejected):
            raise Refused("bad_command")
        if item.get("ax_only"):
            cmd.args["ax_only"] = True
        if cmd.verb in QUIET:
            return {"via": "noop"}
        mapping = self._mapping(look) if look else None
        if cmd.verb in SHOW:
            return self._show(cmd, control, mapping)
        if cmd.verb == "wait":
            for _ in range(round(cmd.args["ms"] / 50)):
                if self._stop.is_set():
                    raise Refused("stopped")
                await asyncio.sleep(0.05)
            return {"via": "noop"}
        if self.mode == "guide":
            raise Refused("guide_mode")
        self._point_at(cmd, control, mapping)
        if self.mode == "dry-run":
            return {"via": "dry-run"}
        if cmd.verb == "open":
            return await self._open(cmd.args["text"])
        if self.app is None or not await self.call(self.desktop.running, self.app):
            raise Refused("no_target_app")
        seen = self.share.kind == "screen" and not (look and look.alone)
        via = await self.call(self.desktop.act, self.mode, cmd, self.app, look, control, mapping, self._stop, seen)
        return {"via": via}

    async def _open(self, name: str) -> dict:
        if self.share.kind == "app":
            raise Refused("off_target_app")
        opened = await self.call(self.desktop.open, name, self.mode == "drive", self._stop)
        if opened.app:
            self.app = opened.app
            if self.mode == "background":
                self._opened = opened.app
        out = {"via": "noop", "open": opened.kind}
        if opened.kind == "app" and opened.app:
            out["opened_app"] = opened.app.name
        return out

    def _point_at(self, cmd, control: Control | None, mapping: Mapping | None) -> None:
        """Tell the companion where this line acts."""
        a = cmd.args
        if control is not None:
            x, y = control.center
        elif mapping is not None and ("x" in a or "x1" in a):
            x, y = mapping.to_global(a.get("x", a.get("x1")), a.get("y", a.get("y1")))
        else:
            self.notify("acting", x=None, y=None, label=describe(cmd))
            return
        self.notify("acting", x=x, y=y, label=describe(cmd))

    def _show(self, cmd, control: Control | None, mapping: Mapping | None) -> dict:
        a, label = cmd.args, cmd.args.get("label", "")
        if cmd.verb == "clear":
            self.notify("ink", shape="clear", points=[], label="")
            return {"via": "overlay"}
        if mapping is None:
            raise Refused("no_frame_mapping")
        if control is not None:
            left, top, right, bottom = control.rect
        if cmd.verb in ("point_at", "el_point"):
            x, y = control.center if control else mapping.to_global(a["x"], a["y"])
            self.notify("acting", x=x, y=y, label=label)
        elif cmd.verb == "el_circle":
            (x, y), r = control.center, max(right - left, bottom - top) / 2 + 8
            self.notify("ink", shape="circle", points=[x, y, r], label=label)
        elif cmd.verb == "circle":
            x, y = _corner(mapping, a["x"], a["y"])
            self.notify("ink", shape="circle", points=[x, y, mapping.scale_delta(a["r"], 0)[0]], label=label)
        elif cmd.verb == "arrow":
            points = [*_corner(mapping, a["x1"], a["y1"]), *_corner(mapping, a["x2"], a["y2"])]
            self.notify("ink", shape="arrow", points=points, label=label)
        elif cmd.verb == "el_highlight":
            self.notify("ink", shape="box", points=[left, top, right, bottom], label=label)
        else:
            x, y = _corner(mapping, a["x"], a["y"])
            dx, dy = mapping.scale_delta(a["w"], a["h"])
            self.notify("ink", shape="box", points=[x, y, x + dx, y + dy], label=label)
        return {"via": "overlay"}

    # ------------------------------------------------------------------ stopping
    async def user_event(self, kind: str) -> None:
        """From the watcher: "escape" (Esc twice) or "input" (the user moved
        the mouse, clicked or typed)."""
        if kind == "escape":
            if self.busy or self.talking or self._running:
                await self.stop("escape")
        elif (
            self.mode == "drive" and self.label == "Working" and time.monotonic() > self._hand_off_until
            and time.monotonic() - self.asked_at > 0.7
        ):  # fmt: skip
            await self.stop("user-input")
            self.notify("problem", text="You took over, so I stopped.")

    async def stop(self, scope: str) -> None:
        """At once, in every mode: the line being run, the ones waiting,
        every held key, and the question on screen."""
        self._stop.set()
        self._stopped = True
        self._seen_stop.clear()
        self.talking, self._early_audio = False, None
        ids = self._drop_queue()
        for key in list(self._questions):
            self._drop_question(key)
        self.label = "Paused"
        self._went_idle()  # the user sees it now; a slow app may take a moment to let go
        released = await self.call(self.desktop.release)
        await self.send("computer.input.nack", scope=scope, cmd_ids=ids, released=released)
        self._running.clear()

    # ------------------------------------------------------------------ questions
    def _drop_question(self, key: str) -> bool:
        timer = self._questions.pop(key, None)
        if timer is None:
            return False
        timer.cancel()
        self.notify("confirm_gone", id=key)
        return True

    async def answer(self, key: str, approved: bool) -> None:
        if self._drop_question(key):
            self._refusal = ""  # after a No, that is the reason
            self._hand_off_until = time.monotonic() + 1.0  # the hand that clicked Allow is still on the mouse
            await self.send("confirm.reply", confirm_id=key, approved=approved is True)

    # ------------------------------------------------------------------ end
    async def close(self) -> None:
        """The connection is gone: let go of everything, send nothing."""
        self._stop.set()
        self._stopped, self.talking = True, False
        for task in (self._camera, self._worker):
            if task:
                task.cancel()
        for key in list(self._questions):
            self._drop_question(key)
        await self.call(self.desktop.release)
        self.label = "Listening"
        self._went_idle()
        if self._own_pool:
            self._pool.shutdown(wait=False)


class _Table:
    """A table sent earlier, as the engine's line parser reads it."""

    def __init__(self, name: str, look: Look):
        self.table, self._elements = name, {e["n"]: e for e in look.table}

    def get(self, n: int) -> dict | None:
        return self._elements.get(n)


def _corner(mapping: Mapping, x: float, y: float) -> tuple[float, float]:
    dx, dy = mapping.scale_delta(x, y)
    return mapping.origin_x + dx, mapping.origin_y + dy


def describe(cmd) -> str:
    """A few words for the companion's label."""
    a = cmd.args
    text = " ".join(str(a.get("text", "")).split())
    short = text[:40] + ("…" if len(text) > 40 else "")
    name = ""
    if isinstance(a.get("element"), dict):
        name = a["element"].get("title") or a["element"].get("label") or a["element"].get("role", "")
        name = " ".join(str(name).split())[:40]
    return {
        "el_press": f"Press {name}", "el_focus": f"Go to {name}", "el_type": f"Type “{short}”", "type": f"Type “{short}”",
        "click": "Click", "double": "Double-click", "drag": "Drag", "scroll": "Scroll", "move": "Move",
        "press": "Press " + "+".join(_KEYS.get(k, k).capitalize() for k in a.get("keys", [])),
        "open": f"Open {short}", "hold": "Hold", "release": "Let go",
    }.get(cmd.verb, "")  # fmt: skip


_KEYS = {"control": "ctrl", "option": "alt", "cmd": "win", "return": "enter", "delete": "backspace", "forwarddelete": "delete"}
