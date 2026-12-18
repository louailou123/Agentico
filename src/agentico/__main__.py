"""Start Agentico: `agentico`, or `python -m agentico`."""

from __future__ import annotations

import ctypes
import faulthandler
import logging
import os
import sys
import threading
from logging.handlers import RotatingFileHandler


# The little arithmetic done here needs one thread; numpy would otherwise
# reserve memory for one per processor core.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")


def _keep_a_log() -> None:
    """Errors only, in ~/.agentico/agentico.log. Never keys, text or pictures."""
    from freefall.home import home

    home().mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(home() / "agentico.log", maxBytes=200_000, backupCount=1, encoding="utf-8")
    logging.basicConfig(handlers=[handler], level=logging.ERROR, format="%(asctime)s %(name)s %(message)s")
    log = logging.getLogger("agentico")
    log.setLevel(logging.INFO)  # steps that were refused, and why; never what was typed
    sys.excepthook = lambda *error: log.error("crashed", exc_info=error)
    threading.excepthook = lambda a: log.error("crashed", exc_info=(a.exc_type, a.exc_value, a.exc_traceback))
    if sys.stderr is None:  # started without a console
        sys.stdout = sys.stderr = open(home() / "output.log", "w", encoding="utf-8", buffering=1)  # noqa: SIM115
    faulthandler.enable(sys.stderr)


def main() -> int:
    _keep_a_log()
    from PySide6.QtWidgets import QApplication

    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Agentico")
    qt = QApplication(sys.argv[:1])
    qt.setApplicationName("Agentico")

    from .ui.app import App, already_running

    if already_running():
        return 0
    from .worker import Worker

    app = App(qt, Worker())
    app.start()
    return qt.exec()


if __name__ == "__main__":
    sys.exit(main())
