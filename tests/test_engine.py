"""The engine: what Agentico changed in it, and running it as a child process."""

import asyncio
import json
import time

import pytest
from websockets.asyncio.client import connect

from agentico.engine import Engine, EnginePlan, brain_proved, owner_fields


# ---------------------------------------------------------------- what we changed
def test_prompt_says_agentico_and_offers_open_on_windows():
    from freefall.brain.prompt import system_prompt

    p = system_prompt(platform="windows", app_client=True, draw=False)
    assert "You are Agentico" in p and "Freefall" not in p
    assert 'open "Name"' in p
    assert "alt+tab" not in p, "open switches apps; a system shortcut would do nothing in Background"
    assert 'open "Name"' not in system_prompt(platform="windows", app_client=False, draw=False)


def test_guide_prompt_names_the_windows_pc():
    from freefall.brain.prompt import system_prompt

    p = system_prompt(platform="windows", guide=True, draw=False)
    assert "Agentico in Guide mode" in p and "Windows" in p and "Mac" not in p


def test_engine_keeps_its_data_apart_from_freefall(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTICO_HOME", str(tmp_path / "a"))
    from freefall import config
    from freefall.audio.local_speech import models_root
    from freefall.safety.acting import lock_path
    from freefall.server import socket_path

    assert config.Config().data_dir == str(tmp_path / "a")
    assert all(p.parent == tmp_path / "a" for p in (socket_path(1), lock_path(), models_root()))
    assert [p.parent for p in config.config_paths()] == [tmp_path / "a"]


def _session(owner, **create):
    from freefall.config import Config
    from freefall.server.session import Session

    sent = []

    class Ws:
        async def send(self, m):
            sent.append(m)

    s = Session(Config(provider="fake:demo", decider="local", stt="off"), Ws())
    s.owner = owner
    asyncio.run(s.create({"mode": "dry-run", "modes": ["dry-run"], "platform": "windows", **create}))
    return s


TABLE = {
    "type": "ax.elements",
    "data": {
        "table": "t1",
        "frame_seq": 1,
        "frame": [100, 100],
        "elements": [{"n": 1, "role": "button", "title": "OK", "x": 1, "y": 1, "w": 9, "h": 9}],
    },
}


def test_our_app_may_send_controls_while_sharing_the_whole_screen():
    s = _session(True, capabilities=["ax.elements"])
    asyncio.run(s.receive(json.dumps(TABLE)))
    assert s.elements.latest.get(1)["title"] == "OK"
    assert s.reads_elements


def test_another_program_may_not():
    s = _session(False, capabilities=["ax.elements"])
    with pytest.raises(ValueError):
        asyncio.run(s.receive(json.dumps(TABLE)))


# ---------------------------------------------------------------- the process
DEMO = EnginePlan(provider="fake:demo", decider="local", stt="off", language="", env={"OPENAI_API_KEY": "sk-test-123"})


@pytest.fixture
def engine():
    e = Engine(DEMO)
    e.start()
    yield e
    e.stop()


async def _create(engine, token):
    async with connect(engine.url) as ws:
        fields = owner_fields(token)
        data = {"mode": "dry-run", "modes": ["dry-run"], "platform": "windows", **fields}
        await ws.send(json.dumps({"type": "session.create", "data": data}))
        async with asyncio.timeout(5):
            return fields["owner_nonce"], json.loads(await ws.recv())


def test_engine_proves_it_is_the_one_we_started(engine):
    nonce, created = asyncio.run(_create(engine, engine.token))
    assert created["type"] == "session.created" and created["data"]["provider"] == "fake:demo"
    assert brain_proved(engine.token, nonce, created["data"]["owner_proof"])
    assert not brain_proved("x" * 64, nonce, created["data"]["owner_proof"])


def test_engine_refuses_a_program_without_the_token(engine):
    from websockets.exceptions import ConnectionClosed

    with pytest.raises(ConnectionClosed):
        asyncio.run(_create(engine, "0" * 64))


def test_key_is_never_on_the_command_line(engine):
    assert not any("sk-test-123" in a for a in engine.args)
    assert engine.env["OPENAI_API_KEY"] == "sk-test-123"


def test_stop_ends_the_process():
    e = Engine(DEMO)
    e.start()
    assert e.alive
    e.stop()
    assert not e.alive


def test_nothing_is_left_behind():
    from freefall.home import home

    home().mkdir(parents=True)
    (home() / "control-1.json").write_text("{}")  # of one that was killed
    e = Engine(EnginePlan("fake:demo", "local", "off"))
    e.start()
    e.stop()
    assert not list(home().glob("control-*.json"))


def test_engine_gets_only_the_keys_of_the_plan(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-the-shell")
    monkeypatch.setenv("FREEFALL_DECIDER", "openai:gpt-6-luna")
    e = Engine(DEMO)
    assert "ANTHROPIC_API_KEY" not in e.env, "a key the user did not choose in Agentico must not be used"
    assert "FREEFALL_DECIDER" not in e.env
    assert e.env["FREEFALL_APP_KEYS"] == "OPENAI_API_KEY"


def test_a_plan_that_cannot_start_says_why():
    e = Engine(EnginePlan(provider="fake:demo", decider="nonsense-decider:x", stt="off", language="", env={}))
    e.args[e.args.index("--port") + 1] = "99999"  # out of range: the engine exits at once
    t = time.monotonic()
    with pytest.raises(RuntimeError, match="port must be"):
        e.start(timeout=30)
    assert time.monotonic() - t < 20
