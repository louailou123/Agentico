"""Which company gets what, and the engine settings that follow from it.

One place decides both, so what the consent page says is what the engine does.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from freefall.first_model import default_model

from .engine import EnginePlan
from .settings import Settings

PC_SPEECH = "whisper:small"  # runs on this PC, 99 languages, 250 MB


@dataclass(frozen=True)
class Vendor:
    label: str
    env: str
    default_model: str
    key_url: str
    transcribes: str = ""  # its speech-to-text, "" when it has none


VENDORS = {
    "openai": Vendor(
        "OpenAI", "OPENAI_API_KEY", default_model("openai"), "https://platform.openai.com/api-keys",
        "openai:gpt-4o-mini-transcribe",
    ),
    "anthropic": Vendor(
        "Anthropic", "ANTHROPIC_API_KEY", default_model("anthropic"), "https://platform.claude.com/settings/keys",
    ),
    "gemini": Vendor(
        "Google Gemini", "GEMINI_API_KEY", default_model("gemini"), "https://aistudio.google.com/apikey",
        "gemini:gemini-3.1-flash-lite",
    ),
    "openrouter": Vendor(
        "OpenRouter", "OPENROUTER_API_KEY", default_model("openrouter"), "https://openrouter.ai/settings/keys",
    ),
}  # fmt: skip

# Model makers as OpenRouter's ids spell them.
_MAKERS = {"anthropic": "Anthropic", "openai": "OpenAI", "google": "Google", "qwen": "Qwen", "deepseek": "DeepSeek"}


@dataclass(frozen=True)
class Recipient:
    company: str
    gets: tuple[str, ...]  # of "screen", "text", "voice"

    @property
    def consent(self) -> str:
        """What is stored when the user agrees: the company and what it gets,
        so a later change that sends it more asks again."""
        return f"{self.company}: voice" if "voice" in self.gets else self.company


def engine_plan(s: Settings, read_key: Callable[[str], str | None], speech_ready: bool) -> EnginePlan:
    vendor = VENDORS.get(s.vendor)
    if vendor is None:
        return EnginePlan("fake:demo", "local", "off")
    key = read_key(s.vendor)
    on_pc = PC_SPEECH if speech_ready else "off"
    return EnginePlan(
        provider=f"{s.vendor}:{s.model or vendor.default_model}",
        # OpenAI's decision model judges risk better than the offline rules.
        # Elsewhere the offline rules do it: no other company is brought in.
        decider="openai:gpt-6-luna" if s.vendor == "openai" else "local",
        stt=on_pc if s.voice == "pc" or not vendor.transcribes else vendor.transcribes,
        language=s.language,
        env={vendor.env: key} if key else {},
    )


def recipients(plan: EnginePlan) -> list[Recipient]:
    vendor, _, model = plan.provider.partition(":")
    if vendor not in VENDORS:
        return []
    company = VENDORS[vendor].label
    if vendor == "openrouter":
        maker = model.partition("/")[0]
        company += f" ({_MAKERS.get(maker, maker)} model)"
    voice = plan.stt.partition(":")[0] == vendor
    return [Recipient(company, ("screen", "text", "voice") if voice else ("screen", "text"))]


def needs_consent(s: Settings, plan: EnginePlan) -> bool:
    return any(r.consent not in s.accepted for r in recipients(plan))
