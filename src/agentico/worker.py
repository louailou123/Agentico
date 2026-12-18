"""Everything that runs beside the user interface: the engine process, the
connection to it, the desktop thread, the microphone and the watcher.

Call the methods from the UI thread; they return at once. What happens comes
back as Qt signals.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, Signal
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, WebSocketException

from . import keys, voice
from .desktop.monitor import Monitor
from .engine import Engine, EnginePlan, brain_proved, owner_fields
from .recipients import engine_plan, needs_consent
from .session import Session, Share
from .settings import Settings


log = logging.getLogger("agentico")


class CannotStart(RuntimeError):
    """The message is for the user."""


class Worker(QObject):
    state = Signal(str)  # idle | listening | thinking | working | waiting
    acting = Signal(object, object, str)  # x, y (None: no place), label
    ink = Signal(str, list, str)
    say = Signal(str)
    task = Signal(str, str, str)  # title, state, note
    problem = Signal(str)
    confirm = Signal(str, str, float)  # id, question, seconds
    confirm_gone = Signal(str)
    level = Signal(float)  # how loud the microphone is
    shortcut_taken = Signal(str)
    consent_needed = Signal()

    def __init__(self, make_desktop=None, recorder=voice.Recorder, watch_input: bool = True) -> None:
        super().__init__()
        if make_desktop is None:
            from .desktop.real import RealDesktop as make_desktop
        self._make_desktop, self._recorder, self._watch_input = make_desktop, recorder, watch_input
        self._settings = Settings()
        self._plan: EnginePlan | None = None
        self._allowed = False
        self._engine: Engine | None = None
        self._session: Session | None = None
        self._reader: asyncio.Task | None = None
        self._closing_ws = None
        self._desktop = None
        self._monitor: Monitor | None = None
        self._talk: _Talk | None = None
        self._one_at_a_time = asyncio.Lock()
        self._jobs: set[asyncio.Task] = set()
        # One thread for everything that touches other apps' windows.
        self._pool = ThreadPoolExecutor(1, "desktop")
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, name="worker", daemon=True)

    # ------------------------------------------------------------------ from the UI thread
    def start(self, settings: Settings) -> None:
        self._thread.start()
        if self._watch_input:
            self._monitor = Monitor(self._input_event, self._shortcut)
        self.configure(settings)

    def configure(self, settings: Settings) -> None:
        """Use these settings from now on. Starts the engine ahead of the
        first request, once the user has agreed to what it sends."""
        settings = Settings(**vars(settings))
        if self._monitor and settings.setup_done:
            try:
                free = self._monitor.set_shortcut(settings.shortcut)
            except ValueError:
                free = False
            if not free:
                self.shortcut_taken.emit(settings.shortcut)
        self._do(self._configure(settings))

    def ask(self, text: str) -> None:
        self._do(self._ask(text))

    def stop(self) -> None:
        self._do(self._stop())

    def answer(self, key: str, approved: bool) -> None:
        self._do(self._answer(key, approved))

    def talk(self, down: bool, seconds: float = 0.0) -> None:
        self._shortcut(down, seconds)

    def quit(self) -> None:
        if not self._thread.is_alive():
            return
        try:
            asyncio.run_coroutine_threadsafe(self._shut(), self.loop).result(10)
        except Exception:
            log.exception("while closing")
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(5)
        if self._monitor:
            self._monitor.close()

    # ------------------------------------------------------------------ plumbing
    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def _do(self, coro) -> None:
        def go() -> None:
            task = self.loop.create_task(self._guard(coro))
            self._jobs.add(task)
            task.add_done_callback(self._jobs.discard)

        self.loop.call_soon_threadsafe(go)

    async def _guard(self, coro) -> None:
        try:
            await coro
        except CannotStart as exc:
            self._idle()
            self.problem.emit(str(exc))
        except (ConnectionClosed, ConnectionError):
            self._idle()  # _listen tells the user once
        except Exception as exc:
            log.exception("unexpected")
            self._idle()
            self.problem.emit(f"Something went wrong: {type(exc).__name__}: {exc}"[:300])

    def _idle(self) -> None:
        self.state.emit("idle")

    def _notify(self, kind: str, **d) -> None:
        match kind:
            case "state":
                if not self._talk:
                    self.state.emit(d["state"])
                self._watch(d["state"] != "idle" or self._talk is not None)
            case "acting":
                self.acting.emit(d["x"], d["y"], d["label"])
            case "ink":
                self.ink.emit(d["shape"], list(d["points"]), d["label"])
            case "say":
                self.say.emit(d["text"])
            case "task":
                self.task.emit(d["title"], d["state"], d["note"])
            case "problem":
                self.problem.emit(d["text"])
            case "confirm":
                self.confirm.emit(d["id"], d["summary"], d["seconds"])
            case "confirm_gone":
                self.confirm_gone.emit(d["id"])

    def _watch(self, on: bool) -> None:
        """The mouse and keyboard are watched only while there is something to stop."""
        if self._monitor and on != getattr(self, "_watching", False):
            self._watching = on
            self._monitor.watch(on)

    # ------------------------------------------------------------------ from the monitor's thread
    def _input_event(self, kind: str) -> None:
        async def tell() -> None:
            if kind == "escape" and self._talk:
                await self._cancel_talk()
            if self._session:
                await self._session.user_event(kind)

        self._do(tell())

    def _shortcut(self, down: bool, seconds: float) -> None:
        self._do(self._talk_down() if down else self._talk_up(seconds))

    # ------------------------------------------------------------------ engine and connection
    async def _configure(self, settings: Settings) -> None:
        async with self._one_at_a_time:
            plan = engine_plan(settings, keys.read, voice.speech_model_ready())
            allowed = settings.setup_done and not needs_consent(settings, plan)
            changed = plan != self._plan
            keep = not changed and allowed and vars(settings) == vars(self._settings)
            self._settings, self._plan, self._allowed = settings, plan, allowed
            if keep:
                return
            await self._disconnect()
            if changed or not allowed:
                await self._stop_engine()
            if allowed:
                await self._start_engine()

    async def _start_engine(self) -> None:
        if self._engine is not None and self._engine.alive:
            return
        engine = Engine(self._plan)
        try:
            await asyncio.to_thread(engine.start)
        except (RuntimeError, OSError) as exc:
            raise CannotStart(str(exc)) from exc
        self._engine = engine

    async def _stop_engine(self) -> None:
        engine, self._engine = self._engine, None
        if engine:
            await asyncio.to_thread(engine.stop)

    async def _connected(self) -> Session:
        """A session for the current settings and app. Nothing is looked at
        or sent before the user has agreed to who receives it."""
        if not self._allowed:
            self.consent_needed.emit()
            raise CannotStart("First read and accept what is sent: open Agentico from the tray.")
        if self._desktop is None:
            self._desktop = await self._on_desktop(self._make_desktop)
        s = self._settings
        share = Share()
        if s.share == "app":
            app = await self._on_desktop(self._desktop.front_app)
            if app is None:
                raise CannotStart("Open the app you want me to work in first. Only that app is shared.")
            share = Share("app", app)
        old = self._session
        if old and old.mode == s.mode and old.share == share and self._reader and not self._reader.done():
            return old
        await self._disconnect()
        await self._start_engine()
        return await self._connect(share)

    def _on_desktop(self, fn, *args):
        return self.loop.run_in_executor(self._pool, fn, *args)

    async def _connect(self, share: Share) -> Session:
        engine, s = self._engine, self._settings
        try:
            ws = await connect(engine.url, proxy=None, compression=None, max_size=8 << 20, open_timeout=10)
        except (OSError, WebSocketException, TimeoutError) as exc:
            raise CannotStart("The engine does not answer. Try again.") from exc
        session = Session(
            self._desktop, ws.send, self._notify, mode=s.mode, share=share, drive_allowed=s.drive_allowed,
            pool=self._pool,
        )  # fmt: skip
        proof = owner_fields(engine.token)
        await session.send("session.create", **session.create(), **proof)
        try:
            async with asyncio.timeout(10):
                created = json.loads(await ws.recv())
        except (ConnectionClosed, TimeoutError, ValueError) as exc:
            raise CannotStart("The engine refused the connection. Restart Agentico.") from exc
        if created.get("type") != "session.created" or not brain_proved(
            engine.token, proof["owner_nonce"], created["data"].get("owner_proof")
        ):
            await ws.close()
            raise CannotStart("Another program answered in place of the engine. Nothing was sent.")
        self._session = session
        self._reader = self.loop.create_task(self._listen(ws, session, engine))
        return session

    async def _listen(self, ws, session: Session, engine: Engine) -> None:
        try:
            async for message in ws:
                if isinstance(message, str):
                    await session.handle(json.loads(message))
        except ConnectionClosed:
            pass
        except asyncio.CancelledError:
            await ws.close()
            raise
        was_busy = session.busy
        await session.close()
        if self._session is session:
            self._session = None
        if was_busy:
            self.problem.emit("The engine stopped in the middle of the task. Nothing more was done. Ask again to restart it.")

    async def _disconnect(self) -> None:
        session, self._session = self._session, None
        reader, self._reader = self._reader, None
        if session and session.busy:
            await session.stop("user-input")
        if reader:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
        if session:
            await session.close()

    # ------------------------------------------------------------------ requests
    async def _ask(self, text: str) -> None:
        async with self._one_at_a_time:
            self.state.emit("thinking")
            session = await self._connected()
            await session.ask(text)
            if not session.busy:
                self._idle()

    async def _stop(self) -> None:
        await self._cancel_talk()
        if self._session and self._session.busy:
            await self._session.stop("escape")

    async def _answer(self, key: str, approved: bool) -> None:
        if self._session:
            await self._session.answer(key, approved)

    # ------------------------------------------------------------------ talking
    async def _talk_down(self) -> None:
        if self._talk:
            return
        if self._plan is not None and self._plan.stt == "off":
            raise CannotStart("Voice is off. Turn on speech in Settings, or click the tray icon and type.")
        talk = self._talk = _Talk()
        talk.recorder = self._recorder(
            lambda pcm: self.loop.call_soon_threadsafe(talk.sound.put_nowait, pcm), self.level.emit
        )
        self.state.emit("listening")
        self._watch(True)
        try:
            await asyncio.to_thread(talk.recorder.start)
            if talk.over:  # let go, or Esc, while the microphone was opening
                await asyncio.to_thread(talk.recorder.stop)
            async with self._one_at_a_time:
                if talk.cancelled:
                    return
                session = await self._connected()
                await session.talk_start()
                while (pcm := await talk.sound.get()) is not None:
                    await session.audio(pcm)
                if talk.cancelled:
                    session.talking = False
                    return
                if self._talk is talk:
                    self._talk = None
                if talk.recorder.silent and talk.seconds >= 0.5:
                    session.talking = False
                    self._idle()
                    self.problem.emit(
                        "The microphone gave no sound. It may be muted, or blocked in Windows Settings > Privacy > Microphone."
                    )
                    return
                await session.talk_end(talk.seconds)
                if not session.busy:
                    self._idle()
        except voice.MicrophoneError as exc:
            raise CannotStart(str(exc)) from exc
        finally:
            await asyncio.to_thread(talk.recorder.stop)
            if self._talk is talk:
                self._talk = None
                self._idle()
            self._watch(bool(self._session and self._session.busy))

    async def _talk_up(self, seconds: float) -> None:
        if talk := self._talk:
            talk.seconds, talk.over = seconds, True
            await asyncio.to_thread(talk.recorder.stop)
            talk.sound.put_nowait(None)

    async def _cancel_talk(self) -> None:
        if talk := self._talk:
            talk.cancelled = True
            await self._talk_up(0.0)

    # ------------------------------------------------------------------ the end
    async def _shut(self) -> None:
        await self._cancel_talk()
        for job in list(self._jobs):
            job.cancel()
        await asyncio.gather(*self._jobs, return_exceptions=True)
        try:
            async with asyncio.timeout(4):  # an app that does not answer must not keep us open
                await self._disconnect()
        except Exception:
            log.exception("while disconnecting")
        await self._stop_engine()
        self._pool.shutdown(wait=False)


class _Talk:
    def __init__(self) -> None:
        self.sound: asyncio.Queue[bytes | None] = asyncio.Queue()
        self.recorder: voice.Recorder | None = None
        self.seconds = 0.0
        self.over = self.cancelled = False
