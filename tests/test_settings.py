"""Settings, keys, and who receives what."""

import json
import uuid

import pytest

from agentico import keys
from agentico.recipients import VENDORS, engine_plan, needs_consent, recipients
from agentico.settings import Settings


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTICO_HOME", str(tmp_path))
    return tmp_path


def plan(read_key=lambda v: "k", speech_ready=True, **kw):
    s = Settings(**kw)
    return s, engine_plan(s, read_key, speech_ready)


def test_defaults_are_the_safe_ones():
    s = Settings.load()
    assert (s.mode, s.share, s.shortcut, s.drive_allowed, s.setup_done) == (
        "dry-run", "screen", "ctrl+shift+space", False, False,
    )  # fmt: skip


def test_round_trip():
    Settings(vendor="openai", model="gpt-6-luna", mode="background", accepted=["OpenAI"]).save()
    assert Settings.load() == Settings(vendor="openai", model="gpt-6-luna", mode="background", accepted=["OpenAI"])


@pytest.mark.parametrize("text", ["", "{", "[]", '{"mode": 3, "accepted": "OpenAI", "shortcut": null}'])
def test_a_damaged_file_gives_defaults(home, text):
    (home / "settings.json").write_text(text, encoding="utf-8")
    assert Settings.load() == Settings()


def test_unknown_mode_and_drive_without_consent_fall_back_to_dry_run(home):
    (home / "settings.json").write_text(json.dumps({"mode": "turbo"}), encoding="utf-8")
    assert Settings.load().mode == "dry-run"
    (home / "settings.json").write_text(json.dumps({"mode": "drive"}), encoding="utf-8")
    assert Settings.load().mode == "dry-run"
    (home / "settings.json").write_text(json.dumps({"mode": "drive", "drive_allowed": True}), encoding="utf-8")
    assert Settings.load().mode == "drive"


def test_key_round_trip():
    name = "test-" + uuid.uuid4().hex
    try:
        assert keys.read(name) is None
        keys.save(name, "sk-é-123")
        assert keys.read(name) == "sk-é-123"
        keys.save(name, "second")
        assert keys.read(name) == "second"
    finally:
        keys.delete(name)
    assert keys.read(name) is None
    keys.delete(name)  # already gone: fine


def test_openai_gets_screen_voice_and_the_safety_question():
    s, p = plan(vendor="openai", model="gpt-6-luna")
    assert (p.provider, p.decider, p.stt) == ("openai:gpt-6-luna", "openai:gpt-6-luna", "openai:gpt-4o-mini-transcribe")
    assert p.env == {"OPENAI_API_KEY": "k"}
    assert [(r.company, "voice" in r.gets, "screen" in r.gets) for r in recipients(p)] == [("OpenAI", True, True)]


def test_anthropic_hears_nothing_because_speech_stays_on_the_pc():
    s, p = plan(vendor="anthropic", model="claude-haiku-5-5")
    assert (p.provider, p.decider, p.stt) == ("anthropic:claude-haiku-5-5", "local", "whisper:small")
    (only,) = recipients(p)
    assert only.company == "Anthropic" and "voice" not in only.gets


def test_voice_is_off_until_the_speech_model_is_there():
    assert plan(vendor="anthropic", model="claude-haiku-5-5", speech_ready=False)[1].stt == "off"


def test_voice_on_this_pc_is_kept_there_even_with_openai():
    _, p = plan(vendor="openai", model="gpt-6-luna", voice="pc")
    assert p.stt == "whisper:small" and "voice" not in recipients(p)[0].gets


def test_openrouter_names_who_runs_the_model():
    _, p = plan(vendor="openrouter", model="anthropic/claude-haiku-5.5")
    assert recipients(p)[0].company == "OpenRouter (Anthropic model)"


def test_changing_company_asks_again():
    s, p = plan(vendor="openai", model="gpt-6-luna", accepted=["OpenAI: voice"])
    assert not needs_consent(s, p)
    s, p = plan(vendor="gemini", model="gemini-3.1-flash-lite", accepted=["OpenAI: voice"])
    assert needs_consent(s, p)


def test_demo_needs_no_key_and_no_consent():
    s, p = plan(read_key=lambda v: None, vendor="demo")
    assert p.provider == "fake:demo" and p.env == {} and p.stt == "off"
    assert recipients(p) == [] and not needs_consent(s, p)


def test_accepting_the_screen_is_not_accepting_the_voice():
    s, p = plan(vendor="openai", model="gpt-6-luna", voice="pc")
    s.accept(p)
    s2 = Settings(vendor="openai", model="gpt-6-luna", accepted=s.accepted)
    assert needs_consent(s2, engine_plan(s2, lambda v: "k", True))


def test_every_vendor_has_what_setup_shows():
    for v in VENDORS.values():
        assert v.label and v.default_model and v.env and v.key_url.startswith("https://")


def test_keys_never_reach_the_settings_file(home):
    s, p = plan(read_key=lambda v: "sk-secret", vendor="openai", model="gpt-6-luna")
    s.accept(p)
    s.save()
    assert "sk-secret" not in (home / "settings.json").read_text(encoding="utf-8")
    assert "sk-secret" not in repr(p)
