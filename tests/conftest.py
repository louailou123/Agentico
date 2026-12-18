import ctypes
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from agentico.desktop import windows


class Fixture:
    """tests/fixture_app.py, running. `saw` waits for a line it printed."""

    def __init__(self, title, x, y, quiet=True):
        args = [sys.executable, str(Path(__file__).parent / "fixture_app.py"), title, str(x), str(y)]
        if quiet:
            args.append("--quiet")
        env = {**os.environ, "PYTHONUTF8": "1"}
        self.p = subprocess.Popen(args, stdout=subprocess.PIPE, text=True, encoding="utf-8", env=env)
        self.lines = []
        self._new = threading.Condition()
        threading.Thread(target=self._read, daemon=True).start()
        self.hwnd = int(self.saw("ready").split()[1])
        self.app = windows.app_of(self.hwnd)
        time.sleep(0.15)  # first paint

    def _read(self):
        for line in self.p.stdout:
            with self._new:
                self.lines.append(line.rstrip("\n"))
                self._new.notify_all()

    def saw(self, start, timeout=5.0):
        deadline = time.monotonic() + timeout
        with self._new:
            while True:
                for line in reversed(self.lines):
                    if line.startswith(start):
                        return line
                left = deadline - time.monotonic()
                if left <= 0 or not self._new.wait(left):
                    raise AssertionError(f"the app never reported {start!r}; it said {self.lines}")

    def close(self):
        self.p.kill()
        self.p.wait(5)


@pytest.fixture
def make_app():
    made = []

    def make(title="Agentico test", x=220, y=160, quiet=True):
        f = Fixture(title, x, y, quiet)
        made.append(f)
        return f

    yield make
    for f in made:
        f.close()


@pytest.fixture
def app(make_app):
    return make_app()


@pytest.fixture(autouse=True)
def own_data_folder(monkeypatch, tmp_path):
    """No test reads or writes the user's real ~/.agentico."""
    monkeypatch.setenv("AGENTICO_HOME", str(tmp_path / "home"))


class _LastInput(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def idle_seconds():
    info = _LastInput(ctypes.sizeof(_LastInput))
    ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info))
    return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000


@pytest.fixture
def alone():
    """For tests that bring a window to the front: never while somebody is
    using the PC. It would get in their way, and their input in the test's."""
    end = time.monotonic() + 8
    while idle_seconds() < 4:
        if time.monotonic() > end:
            pytest.skip("somebody is using this PC")
        time.sleep(0.5)
