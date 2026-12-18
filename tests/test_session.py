"""The session's rules, with a fake desktop and a recorded wire."""

import asyncio
import json
import time
from threading import Event

import pytest

from agentico.desktop import Refused
from agentico.desktop.capture import Shot
from agentico.desktop.controls import Control, Reading
from agentico.desktop.launch import Opened
from agentico.desktop.windows import App
from agentico.session import Look, Session, Share

NOTES = App(1, 1, "notes.exe", "Notes")
MAIL = App(2, 1, "mail.exe", "Mail")
OK = Control("button", "OK", (100, 100, 140, 120))
NAME = Control("field", "Name", (200, 100, 300, 120))


class FakeDesktop:
    def __init__(self):
        self.front, self.ran, self.looks, self.released, self.opened = NOTES, [], 0, 0, []
        self.alive = {NOTES, MAIL}
        self.picture = b"jpeg"
        self.fail = None
        self.block: Event | None = None
        self.held = []

    def front_app(self):
        return self.front

    def running(self, app):
        return app in self.alive

    def look(self, app, share, mode):
        self.looks += 1
        if share == "app" and app not in self.alive:
            return None
        shot = Shot(self.picture, 1000, 500, (0, 0, 2000, 1000))
        table = [
            {"n": 1, "role": "button", "title": "OK", "x": 50, "y": 50, "w": 20, "h": 10},
            {"n": 2, "role": "field", "title": "Name", "x": 100, "y": 50, "w": 50, "h": 10},
        ]
        return Look(
            shot, table, {1: OK, 2: NAME}, Reading([OK, NAME], []), time.monotonic(), None, app.name if app else None,
            alone=self.alone,
        )  # fmt: skip

    def act(self, mode, cmd, app, look, control, mapping, stop, visible_only):
        self.ran.append((mode, cmd.raw, app.name if app else None, control.name if control else None))
        self.visible_only = visible_only
        if self.block:
            self.block.set()
            assert stop.wait(5), "never told to stop"
            raise Refused("stopped")
        if self.fail:
            raise Refused(self.fail)
        return "ax-press"

    def open(self, name, front, stop=None):
        self.opened.append((name, front))
        return Opened("app", MAIL, "Mail")

    def release(self):
        self.released += 1
        held, self.held = self.held, []
        return held

    def pointer(self):
        return 10, 20

    def reveal(self, app):
        self.revealed = app

    revealed = None
    alone = False


class Rig:
    def __init__(self, mode="dry-run", share="screen", scale=0.02):
        self.desktop, self.sent, self.said = FakeDesktop(), [], []
        self.s = Session(self.desktop, self._send, self._notify, mode=mode, share=Share(share, NOTES if share == "app" else None))
        self.n = 0

    async def _send(self, message):
        self.sent.append(message)

    def _notify(self, kind, **data):
        self.said.append((kind, data))

    def events(self, kind):
        return [json.loads(m)["data"] for m in self.sent if isinstance(m, str) and json.loads(m)["type"] == kind]

    def order(self):
        return [json.loads(m)["type"] if isinstance(m, str) else "frame" for m in self.sent]

    def results(self):
        return {r["cmd_id"]: r for d in self.events("computer.command.results") for r in d["results"]}

    def told(self, kind):
        return [d for k, d in self.said if k == kind]

    async def event(self, kind, **data):
        await self.s.handle({"type": kind, "data": data})

    async def label(self, label):
        await self.event("computer.label.updated", label=label)

    async def command(self, line, mode=None, wait=True, **extra):
        self.n += 1
        cmd_id = f"c_{self.n:012}"
        item = {"cmd_id": cmd_id, "line": line, "seq": 1, "frame_seq": 1, "mode": mode or self.s.mode, **extra}
        await self.event("computer.commands", cmds=[item])
        if wait:
            async with asyncio.timeout(3):
                while cmd_id not in self.results():
                    await asyncio.sleep(0.005)
        return self.results().get(cmd_id)

    async def started(self, text="do it"):
        await self.s.ask(text)
        await self.label("Working")
        return self


def run(coro):
    async def main():
        async with asyncio.timeout(20):
            return await coro

    return asyncio.run(main())


ELEMENT = {"element": {"table": "t1", "n": 1}}


# ------------------------------------------------------------------ asking
def test_the_engine_sees_the_screen_and_controls_before_the_request():
    async def go():
        r = Rig()
        await r.s.ask("open my mail")
        order = r.order()
        assert order.index("frame") < order.index("media.frame.meta") < order.index("ax.elements")
        assert order.index("ax.elements") < order.index("client.state") < order.index("input.text.append")
        assert r.events("input.text.append") == [{"text": "open my mail", "pointer": {"x": 5, "y": 10}}]
        assert r.events("client.state")[0]["frontmost_app"] == "Notes"
        await r.s.close()

    run(go())


def test_nothing_is_captured_while_idle():
    async def go():
        r = Rig()
        await asyncio.sleep(0.4)
        assert r.desktop.looks == 0
        await r.started()
        await asyncio.sleep(0.4)
        assert r.desktop.looks >= 2
        await r.label("Listening")
        await asyncio.sleep(0.3)
        n = r.desktop.looks
        await asyncio.sleep(0.6)
        assert r.desktop.looks == n
        await r.s.close()

    run(go())


def test_the_greeting_of_a_new_connection_does_not_end_the_request():
    """The engine says "Listening" when a session opens; it can arrive after
    the request went out."""

    async def go():
        r = Rig()
        await r.s.ask("do it")
        await r.label("Listening")
        assert r.s.busy and [d["state"] for d in r.told("state")] == ["thinking"]
        n = r.desktop.looks
        await asyncio.sleep(0.4)
        assert r.desktop.looks > n, "stopped looking in the middle of a task"
        await r.s.close()

    run(go())


def test_an_unchanged_screen_is_not_sent_again():
    async def go():
        r = Rig()
        await r.started()
        await asyncio.sleep(0.8)
        assert r.desktop.looks >= 3 and r.order().count("frame") == 1
        r.desktop.picture = b"other"
        await asyncio.sleep(0.5)
        assert r.order().count("frame") == 2
        await r.s.close()

    run(go())


def test_app_only_with_no_window_sends_nothing_and_says_so():
    async def go():
        r = Rig(share="app")
        r.desktop.alive = set()
        await r.s.ask("do it")
        assert r.sent == [] and "Notes" in r.told("problem")[0]["text"]

    run(go())


def test_create_names_the_app_only_when_one_app_is_shared():
    async def go():
        c = Rig().s.create()
        assert "target_app" not in c and c["capture"] == "screen" and "ax.elements" in c["capabilities"]
        c = Rig(share="app").s.create()
        assert c["target_app"] == "Notes" and c["capture"] == "app"
        assert c["platform"] == "windows" and c["drive_consent"] is False

    run(go())


# ------------------------------------------------------------------ acting
def test_dry_run_does_nothing_but_shows_where():
    async def go():
        r = await Rig().started()
        for line, extra in (("press #1", ELEMENT), ("click 60 55", {}), ('type "x"', {}), ('open "Mail"', {})):
            assert (await r.command(line, **extra))["observed"]["via"] == "dry-run"
        assert r.desktop.ran == [] and r.desktop.opened == []
        assert [(a["x"], a["y"]) for a in r.told("acting")[:2]] == [(120, 110), (121, 111)]
        await r.s.close()

    run(go())


def test_background_runs_on_the_control_the_model_saw():
    async def go():
        r = await Rig("background").started()
        res = await r.command("press #1", **ELEMENT)
        assert res["ok"] and res["observed"]["via"] == "ax-press"
        assert r.desktop.ran == [("background", "press #1", "Notes", "OK")]
        res = await r.command("press #1", element={"table": "t999", "n": 1})
        assert (res["ok"], res["error"]) == (False, "stale_target")
        await r.s.close()

    run(go())


def test_a_refusal_goes_back_to_the_engine():
    async def go():
        r = await Rig("background").started()
        r.desktop.fail = "element_disabled"
        res = await r.command("press #1", **ELEMENT)
        assert (res["ok"], res["error"]) == (False, "element_disabled")
        await r.s.close()

    run(go())


def test_a_line_for_another_mode_is_refused():
    async def go():
        r = await Rig("background").started()
        assert (await r.command("click 5 5", mode="drive"))["error"] == "mode_unavailable"
        assert r.desktop.ran == []
        await r.s.close()

    run(go())


@pytest.mark.parametrize("line", ["click 5 5", 'type "x"', "press return", 'open "Mail"', "press #1", "scroll 5 5 0 9"])
def test_guide_never_acts(line):
    async def go():
        r = await Rig("guide").started()
        res = await r.command(line, **(ELEMENT if "#" in line else {}))
        assert (res["ok"], res["error"]) == (False, "guide_mode")
        assert r.desktop.ran == [] and r.desktop.opened == []
        await r.s.close()

    run(go())


def test_guide_points_and_draws():
    async def go():
        r = await Rig("guide").started()
        assert (await r.command('point #1 "Here"', **ELEMENT))["ok"]
        assert r.told("acting")[-1] == {"x": 120, "y": 110, "label": "Here"}
        await r.command("circle 100 100 10")
        assert r.told("ink")[-1] == {"shape": "circle", "points": [200, 200, 20], "label": ""}
        await r.command("highlight 10 10 40 20")
        assert r.told("ink")[-1] == {"shape": "box", "points": [20, 20, 100, 60], "label": ""}
        await r.command("clear")
        assert r.told("ink")[-1]["shape"] == "clear"
        await r.s.close()

    run(go())


def test_open_moves_the_work_to_the_opened_app():
    async def go():
        r = await Rig("background").started()
        res = await r.command('open "Mail"')
        assert res["observed"]["open"] == "app" and r.desktop.opened == [("Mail", False)]
        await r.command("press #1", **ELEMENT)
        assert r.desktop.ran[-1][2] == "Mail"
        await r.s.close()

    run(go())


@pytest.mark.parametrize("alone", [True, False])
def test_a_point_counts_in_a_covered_app_only_when_the_model_saw_that_app(alone):
    async def go():
        r = Rig("background")
        r.desktop.alone = alone
        await r.started()
        await r.command("click 100 100")
        assert r.desktop.visible_only is not alone
        await r.s.close()

    run(go())


def test_a_picture_asked_for_before_another_app_opened_is_not_sent():
    """It waited behind the opening, and shows the app worked on before."""

    async def go():
        r = await Rig("background").started()
        look = r.desktop.look

        def opened_meanwhile(app, share, mode):
            r.desktop.look = look
            r.s.app = MAIL
            return look(app, share, mode)

        r.desktop.look = opened_meanwhile
        assert await r.s._look()
        assert r.s._last.front == "Mail" and r.events("client.state")[-1]["frontmost_app"] == "Mail"
        await r.s.close()

    run(go())


def test_what_was_opened_is_shown_when_the_task_is_done():
    async def go():
        for mode, revealed in (("background", MAIL), ("dry-run", None)):
            r = await Rig(mode).started()
            await r.command('open "Mail"')
            assert r.desktop.revealed is None, "in the middle of the task"
            await r.event("task.updated", title="open mail", state="done", notes=[])
            assert r.desktop.revealed == revealed
            await r.s.close()

    run(go())


def test_with_one_app_shared_another_cannot_be_opened():
    async def go():
        r = await Rig("background", "app").started()
        assert (await r.command('open "Mail"'))["error"] == "off_target_app"
        assert r.desktop.opened == []
        await r.s.close()

    run(go())


def test_acting_on_a_closed_app_says_there_is_none():
    async def go():
        r = await Rig("background").started()
        r.desktop.alive = set()
        assert (await r.command("press #1", **ELEMENT))["error"] == "no_target_app"
        await r.s.close()

    run(go())


def test_one_app_shared_and_closed_ends_the_task():
    async def go():
        r = await Rig("background", "app").started()
        r.desktop.alive = set()
        await asyncio.sleep(0.8)
        assert r.events("computer.input.nack") and "Notes was closed" in r.told("problem")[0]["text"]
        await r.s.close()

    run(go())


# ------------------------------------------------------------------ stopping
def test_stop_interrupts_the_line_that_is_running():
    async def go():
        r = await Rig("drive").started()
        r.desktop.block, r.desktop.held = Event(), ["shift"]
        await r.command('type "a long text"', wait=False)
        await r.command("press return", wait=False)
        while not r.desktop.block.is_set():
            await asyncio.sleep(0.005)
        await r.s.user_event("escape")
        nack = r.events("computer.input.nack")[0]
        assert nack["scope"] == "escape" and nack["released"] == ["shift"] and len(nack["cmd_ids"]) == 2
        await asyncio.sleep(0.05)
        assert len(r.desktop.ran) == 1, "the line after it ran"
        await r.s.close()

    run(go())


def test_a_wait_does_not_delay_a_stop():
    async def go():
        r = await Rig("background").started()
        await r.command("wait 9000", wait=False)
        t = time.monotonic()
        await r.s.user_event("escape")
        assert time.monotonic() - t < 0.5
        await r.s.close()

    run(go())


def test_a_line_already_on_its_way_after_a_stop_is_not_run():
    async def go():
        r = await Rig("background").started()
        await r.s.user_event("escape")
        assert (await r.command("press #1", **ELEMENT))["error"] == "stopped"
        assert r.desktop.ran == []
        await r.label("Paused")
        await r.started("again")
        assert (await r.command("press #1", **ELEMENT))["ok"]
        await r.s.close()

    run(go())


@pytest.mark.parametrize("mode, stops", [("drive", True), ("background", False), ("dry-run", False), ("guide", False)])
def test_the_users_own_input_stops_drive_only(mode, stops):
    async def go():
        r = await Rig(mode).started()
        r.s.asked_at -= 5
        await r.s.user_event("input")
        assert bool(r.events("computer.input.nack")) is stops
        await r.s.close()

    run(go())


def test_moving_the_mouse_to_answer_a_question_does_not_stop_drive():
    async def go():
        r = await Rig("drive").started()
        r.s.asked_at -= 5
        await r.label("Waiting for you")
        await r.s.user_event("input")
        assert not r.events("computer.input.nack")
        await r.s.close()

    run(go())


def test_escape_while_idle_sends_nothing():
    async def go():
        r = Rig()
        await r.s.user_event("escape")
        assert r.sent == []

    run(go())


def test_a_new_request_replaces_the_running_one():
    async def go():
        r = await Rig("background").started("one")
        asking = asyncio.create_task(r.s.ask("two"))
        await asyncio.sleep(0.05)
        assert r.events("computer.input.nack") and len(r.events("input.text.append")) == 1
        await r.label("Paused")
        await asking
        assert [e["text"] for e in r.events("input.text.append")] == ["one", "two"]
        await r.s.close()

    run(go())


# ------------------------------------------------------------------ confirming
def test_confirmation_answers_once():
    async def go():
        r = await Rig("background").started()
        await r.event("confirm.request", confirm_id="k1", summary='press #1 (button "Send")', countdown_s=60)
        assert r.told("confirm")[0]["summary"] == 'press #1 (button "Send")'
        await r.s.answer("k1", True)
        await r.s.answer("k1", False)
        assert r.events("confirm.reply") == [{"confirm_id": "k1", "approved": True}]
        await r.s.close()

    run(go())


def test_an_unanswered_confirmation_is_a_no():
    async def go():
        r = await Rig("background").started()
        await r.event("confirm.request", confirm_id="k1", summary="x", countdown_s=0.1)
        await asyncio.sleep(0.25)
        assert r.events("confirm.reply") == [{"confirm_id": "k1", "approved": False}]
        assert r.told("confirm_gone") == [{"id": "k1"}]
        await r.s.answer("k1", True)
        assert len(r.events("confirm.reply")) == 1
        await r.s.close()

    run(go())


def test_stop_cancels_the_question():
    async def go():
        r = await Rig("background").started()
        await r.event("confirm.request", confirm_id="k1", summary="x", countdown_s=60)
        await r.s.user_event("escape")
        assert r.told("confirm_gone") == [{"id": "k1"}]
        await r.s.answer("k1", True)
        assert not [e for e in r.events("confirm.reply") if e["approved"]]
        await r.s.close()

    run(go())


# ------------------------------------------------------------------ voice
def test_voice_goes_out_as_audio_with_the_screen():
    async def go():
        r = Rig()
        await r.s.talk_start()
        await r.s.audio(b"\1\0" * 480)
        await r.s.talk_end(1.0)
        media = [m for m in r.sent if isinstance(m, bytes)]
        assert {m[0] for m in media} == {1, 2}
        assert r.order()[-1] == "input.audio.end"
        assert r.events("input.audio.end") == [{"pointer": {"x": 5, "y": 10}}]
        await r.s.close()

    run(go())


def test_a_tap_on_the_talk_keys_sends_no_request():
    async def go():
        r = Rig()
        await r.s.talk_start()
        await r.s.audio(b"\1\0" * 480)
        await r.s.talk_end(0.1)
        assert not r.events("input.audio.end") and "Hold" in r.told("problem")[0]["text"]
        assert not any(isinstance(m, bytes) and m[0] == 2 for m in r.sent), "audio went out for a tap"
        await r.s.close()

    run(go())


# ------------------------------------------------------------------ telling
def test_the_state_follows_the_engine():
    async def go():
        r = await Rig().started()
        for label in ("Thinking", "Waiting for you"):
            await r.label(label)
        await r.event("task.updated", task_id=1, title="do it", state="done", notes=["did it"], origin="user")
        await r.label("Listening")
        states = [d["state"] for d in r.told("state")]
        assert states == ["thinking", "working", "thinking", "waiting", "idle"]
        assert r.told("task")[-1] == {"title": "do it", "state": "done", "note": "did it"}
        await r.s.close()

    run(go())


def test_engine_errors_reach_the_user():
    async def go():
        r = Rig()
        await r.event("error", code="missing_key", message="No key for OpenAI. Paste it in Settings.")
        assert r.told("problem") == [{"text": "No key for OpenAI. Paste it in Settings."}]

    run(go())


# ------------------------------------------------------------------ when it gives up
@pytest.mark.parametrize(
    "code, words", [("background_keys", "Drive"), ("secure_field", "password"), ("app_not_responding", "did not answer")]
)
def test_a_stop_after_a_refusal_says_why(code, words, caplog):
    async def go():
        r = await Rig("background").started()
        r.desktop.fail = code
        await r.command('type "my secret"')
        await r.event("error", code="stopped", message="Task stopped: command failed or denied")
        text = r.told("problem")[-1]["text"]
        assert words in text and "command failed" not in text
        assert code in caplog.text and "my secret" not in caplog.text
        await r.s.close()

    run(go())


def test_a_refusal_it_worked_around_is_not_the_reason():
    async def go():
        r = await Rig("background").started()
        r.desktop.fail = "background_keys"
        await r.command("press return")
        r.desktop.fail = None
        await r.command("press #1", **ELEMENT)
        await r.event("error", code="stopped", message="Task stopped: command failed or denied")
        assert "Drive" not in r.told("problem")[-1]["text"]
        await r.s.close()

    run(go())
