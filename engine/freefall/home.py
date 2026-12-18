"""Agentico: the one folder this engine reads and writes.

Upstream keeps its data in ~/.freefall and its config in ~/.config/freefall.
Agentico uses a folder of its own, so it never mixes with an installed
Freefall. Read at call time, so tests can point it elsewhere."""

from __future__ import annotations

import os
from pathlib import Path


def home() -> Path:
    return Path(os.environ.get("AGENTICO_HOME") or Path.home() / ".agentico")
