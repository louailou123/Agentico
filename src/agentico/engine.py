"""Runs the engine (`engine/freefall`) as a child process.

The engine plans, talks to the model and decides what is safe. It listens on
127.0.0.1 only and serves nobody but the app that started it: both sides prove
they hold a random token, and the token itself never crosses the socket.
"""

from __future__ import annotations

import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field

from freefall.config import DEFAULT_KEY_ENVS
from freefall.home import home
from freefall.server import OWNER_APP_ROLE, OWNER_BRAIN_ROLE, OWNER_TOKEN_ENV, owner_proof

KEY_ENVS = frozenset(name for names in DEFAULT_KEY_ENVS.values() for name in names)


@dataclass(frozen=True)
class EnginePlan:
    provider: str  # "openai:gpt-6-luna", "fake:demo"
    decider: str  # what judges risk: "local" or "openai:..."
    stt: str  # speech to text: "openai:...", "whisper:small", "off"
    language: str = ""  # spoken language, "" = detect
    env: dict[str, str] = field(default_factory=dict, repr=False)  # API keys


def owner_fields(token: str) -> dict[str, str]:
    """What session.create carries to prove we started this engine."""
    nonce = secrets.token_hex(32)
    return {"owner_nonce": nonce, "owner_proof": owner_proof(token, OWNER_APP_ROLE, nonce)}


def brain_proved(token: str, nonce: str, proof: object) -> bool:
    """The engine's half: False means another program holds the port."""
    return isinstance(proof, str) and secrets.compare_digest(proof, owner_proof(token, OWNER_BRAIN_ROLE, nonce))


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Engine:
    def __init__(self, plan: EnginePlan):
        self.plan = plan
        self.token = secrets.token_hex(32)
        self.port = _free_port()
        self.url = f"ws://127.0.0.1:{self.port}/v1/session"
        self.args = [
            _python(), "-B", "-m", "freefall", "serve", "--port", str(self.port),
            "--provider", plan.provider, "--decider", plan.decider, "--stt", plan.stt,
        ]  # fmt: skip
        if plan.language:
            self.args += ["--stt-language", plan.language]
        # Only what the user chose in Agentico: no key and no setting that
        # happens to be in their environment.
        self.env = {
            k: v for k, v in os.environ.items() if k.upper() not in KEY_ENVS and not k.upper().startswith("FREEFALL_")
        }
        self.env |= plan.env
        self.env |= {
            OWNER_TOKEN_ENV: self.token,
            "FREEFALL_APP_KEYS": ",".join(sorted(KEY_ENVS & plan.env.keys())),
            "FREEFALL_EXIT_WITH_APP": "1",  # it ends when our pipe to it closes, even if we crash
            "AGENTICO_HOME": str(home()),
            "PYTHONUTF8": "1",
            "PYTHONUNBUFFERED": "1",
        }
        self._proc: subprocess.Popen | None = None
        self._lines: deque[str] = deque(maxlen=60)
        self._ready = threading.Event()

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def tail(self) -> str:
        """The engine's last lines of output, for an error message."""
        return "\n".join(self._lines)

    def start(self, timeout: float = 60) -> None:
        """Start and wait until it listens. RuntimeError says why it did not."""
        home().mkdir(parents=True, exist_ok=True)
        for left in home().glob("control-*.json"):  # of engines that ended with their app
            left.unlink(missing_ok=True)
        self._proc = subprocess.Popen(
            self.args, env=self.env, cwd=home(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW,
        )  # fmt: skip
        reader = threading.Thread(target=self._read, args=(self._proc.stdout,), name="engine-output", daemon=True)
        reader.start()
        deadline = time.monotonic() + timeout
        while not self._ready.wait(0.05):
            if not self.alive:
                reader.join(2)
                raise RuntimeError(f"The engine stopped while starting. {self._last_error()}")
            if time.monotonic() > deadline:
                self.stop()
                raise RuntimeError(f"The engine did not start within {timeout:.0f} seconds.")

    def _last_error(self) -> str:
        errors = [line for line in self._lines if line.lower().startswith("error")]
        return (errors or list(self._lines) or ["It gave no reason."])[-1]

    def _read(self, out) -> None:
        for line in out:
            self._lines.append(line.rstrip())
            if line.startswith("brain listening"):
                self._ready.set()

    def stop(self) -> None:
        p = self._proc
        if p is None:
            return
        if p.poll() is None:
            p.stdin.close()  # it exits when this pipe closes
            try:
                p.wait(3)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(3)
        (home() / f"control-{self.port}.json").unlink(missing_ok=True)


def _python() -> str:
    """python.exe even when the app itself runs under pythonw.exe."""
    exe = sys.executable
    if exe.lower().endswith("pythonw.exe"):
        console = exe[: -len("pythonw.exe")] + "python.exe"
        if os.path.exists(console):
            return console
    return exe
