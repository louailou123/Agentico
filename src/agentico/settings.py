"""What the user chose. Kept in settings.json; keys are not (see keys.py)."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields

from freefall.home import home

MODES = ("dry-run", "background", "drive", "guide")
SHARE = ("screen", "app")  # the whole screen, or only the app being used
VOICE = ("auto", "pc")  # the model's company when it transcribes, or always on this PC


@dataclass
class Settings:
    vendor: str = ""
    model: str = ""
    mode: str = "dry-run"
    share: str = "screen"
    shortcut: str = "ctrl+shift+space"
    language: str = ""  # spoken language, "" = detect
    voice: str = "auto"
    drive_allowed: bool = False
    accepted: list[str] = field(default_factory=list)  # who may receive what, as recipients.py names it
    setup_done: bool = False

    @classmethod
    def load(cls) -> Settings:
        try:
            raw = json.loads((home() / "settings.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        s = cls()
        if isinstance(raw, dict):
            for f in fields(cls):
                value = raw.get(f.name)
                if type(value) is type(getattr(s, f.name)):
                    setattr(s, f.name, value)
        s.accepted = [a for a in s.accepted if isinstance(a, str)]
        s.repair()
        return s

    def repair(self) -> None:
        if self.mode not in MODES or (self.mode == "drive" and not self.drive_allowed):
            self.mode = "dry-run"
        if self.share not in SHARE:
            self.share = "screen"
        if self.voice not in VOICE:
            self.voice = "auto"

    def save(self) -> None:
        folder = home()
        folder.mkdir(parents=True, exist_ok=True)
        tmp = folder / "settings.json.tmp"
        tmp.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, folder / "settings.json")

    def accept(self, plan) -> None:
        """The user agreed to what `plan` sends."""
        from .recipients import recipients

        self.accepted = sorted({*self.accepted, *(r.consent for r in recipients(plan))})
