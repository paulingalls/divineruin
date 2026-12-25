# proof-family: sessions
"""Quest guidance through the session-owned background and room transport."""

import asyncio
import json
import time
import uuid
from contextlib import AsyncExitStack, asynccontextmanager
from unittest.mock import patch

import pytest
from _prompt_render_fixtures import text_instructions
from _test_steps import TestSteps
from acceptance._livekit_client import play_audio_frames, wait_for_audio_track
from acceptance.first_episode_harness import (
    EpisodeStream,
    _delete_saved_player,
    episode,
    prepare_persisted_player,
    until,
)
from acceptance.first_episode_settlement_harness import save_rider_state
from acceptance.multiplayer_voice._harness import PLAYER_TWO_SPEECH
from acceptance.multiplayer_voice.test_guest_leaves import ToneTTS
from acceptance.rider_reentry_walk import saved_rider
from acceptance.session_limits_harness import ManualClock
from acceptance.test_leave_summary import send as send_leave
from livekit import rtc
from livekit.agents.voice import SpeechHandle
from quest_fixtures import stored_quest_progress

import background_process
import combat_down
import db
import db_mutations
import db_quest_queries
from quest_authority import advance_quest_db
from session_data import CombatParticipant, CombatState, SessionData

# Pins Greyvale hints, journal, and Lira/Sable guidance.
pytestmark = [pytest.mark.asyncio, pytest.mark.pack_acceptance]

QUEST = "greyvale_anomaly"
NUDGE = "The reports from the farms all come from up north."
SUGGESTION = "I'd start where people heard the trouble for themselves."
POINTER = "Take the north road to Millhaven."
NEXT_NUDGE = "Talk of the Hollow dies down when strangers come near."
JOURNAL = "Briefly speak the quest journal in this order:"
MAIN = "The Greyvale Anomaly: Travel to Millhaven and investigate the Hollow reports."
NEXT_MAIN = "The Greyvale Anomaly: Talk to Millhaven's residents and learn what they've seen."
SIDE = "What Aldric Found: Learn about Aldric from Millhaven's residents."


async def start_quest(player_id, quest=QUEST):
    await db_mutations.set_player_quest(player_id, quest, await stored_quest_progress(quest, 0))


async def prepare(player_id):
    await prepare_persisted_player(player_id)
    await start_quest(player_id)


@asynccontextmanager
async def guidance(server, tmp_path, *, prepare_player=prepare, solo=False):
    clock = ManualClock()
    with patch("background_process.LimitClock", return_value=clock):
        initial_agent = "GuidedSceneAgent" if solo else "ExplorationAgent"
        async with episode(server, tmp_path, prepare=prepare_player, initial_agent=initial_agent) as run:
            if solo:
                assert (await run.command("advance_guided_beat", {"companion_choice": "accept"}))[
                    "guided_scene_complete"
                ]
            await until(lambda: run.session.current_speech is None and clock.waiting is not None)
            yield run, clock


def queued(run, text):
    return [cue for _, cue in run.speeches if text in cue]


async def step(run, clock, deadline, text):
    count = len(queued(run, text))
    request_start = len(run.requests)
    steps = TestSteps()
    with steps.step("check guidance before deadline"):
        await clock.advance_to(deadline - 0.001)
        await asyncio.sleep(0.08)
        assert len(queued(run, text)) == count
    with steps.step("advance to guidance deadline"):
        await clock.advance_to(deadline)
    with steps.step("queue guidance and request its reply"):
        await until(
            lambda: (
                len(queued(run, text)) == count + 1
                and any(
                    text in (getattr(item, "text_content", None) or "")
                    for request in run.requests[request_start:]
                    for item in request["chat_ctx"].items
                )
            )
        )
    with steps.step("settle guidance speech and rearm clock"):
        await until(lambda: run.session.current_speech is None and clock.waiting is not None)
    return queued(run, text)[-1]


async def test_live_loop_escalates(livekit_server, reset_db_pool, tmp_path):
    async def two_quests(player_id):
        await prepare(player_id)
        await start_quest(player_id, "investigate_aldric")
        await save_rider_state(player_id)

    async with guidance(livekit_server, tmp_path, prepare_player=two_quests) as (run, clock):
        rendered = []
        original = ToneTTS.synthesize

        def tone(tts, text, **kwargs):
            rendered.append(text)
            return original(tts, text, **kwargs)

        run.model.render = lambda ctx: (
            NUDGE
            if any("using this nudge: " + NUDGE in (getattr(item, "text_content", None) or "") for item in ctx.items)
            else "The mist stirs around you."
        )
        track = await wait_for_audio_track(run.player, identity="episode-agent")
        stream = rtc.AudioStream(track)
        try:
            with patch.object(ToneTTS, "synthesize", tone):
                assert "ambient narration" in await step(run, clock, 18, NUDGE)
                assert NUDGE in " ".join(rendered)
                async with asyncio.timeout(4):
                    async for frame in stream:
                        if max(abs(sample) for sample in frame.frame.data) > 500:
                            break
                    else:
                        pytest.fail("No audible tone received from the room")
        finally:
            await stream.aclose()

        assert "[COMPANION_LIRA," in await step(run, clock, 36, SUGGESTION)
        direct = await step(run, clock, 54, POINTER)
        assert SIDE in direct and MAIN not in direct
        journal = await step(run, clock, 72, JOURNAL)
        assert journal.index(MAIN) < journal.index(SIDE)
        await clock.advance_to(93)
        await until(lambda: clock.waiting is not None and clock.waiting > 93)
        assert len(run.speeches) == 4

        request_start = len(run.requests)
        run.stt.transcript = "What were we doing?"
        await run.turn("query_info", kind="location", target_id="accord_market_square")
        matching = [
            item.text_content
            for request in run.requests[request_start:]
            for item in request["chat_ctx"].items
            if "speak these journal objectives in order" in (getattr(item, "text_content", None) or "")
        ]
        assert matching and all(text.index(MAIN) < text.index(SIDE) for text in matching)
        run.model.render = None
        await until(lambda: run.session.current_speech is None)
        await step(run, clock, 111, NUDGE)


@pytest.mark.parametrize("companion", ["unconscious", "sable"])
async def test_companion_level(livekit_server, reset_db_pool, tmp_path, companion):
    async def saved(player_id):
        await prepare_persisted_player(player_id, archetype="spy" if companion == "sable" else "warrior")
        await start_quest(player_id)

    async with guidance(livekit_server, tmp_path, prepare_player=saved) as (run, clock):
        await step(run, clock, 18, NUDGE)
        ally_state = run.session.userdata.companion
        if companion == "sable":
            suggestion = await step(run, clock, 36, SUGGESTION)
            assert "Sable is non-verbal" in suggestion and "[COMPANION_SABLE," not in suggestion
        else:
            assert ally_state is not None
            ally = CombatParticipant(ally_state.id, ally_state.name, "companion", 1, 0, 10, 10, is_fallen=True)
            combat_down.sync_companion_consciousness(run.session.userdata, CombatState("encounter", [ally], [ally.id]))
            await step(run, clock, 36, POINTER)
            await step(run, clock, 54, JOURNAL)
            await clock.advance_to(95)
            await until(lambda: clock.waiting is not None and clock.waiting > 95)
            assert len(run.speeches) == 3 and not queued(run, SUGGESTION)


async def test_interrupted_cue_repeats_its_level_after_the_floor_clears(livekit_server, reset_db_pool, tmp_path):
    async with guidance(livekit_server, tmp_path) as (run, clock):
        await clock.advance_to(18)
        await until(lambda: queued(run, NUDGE) and run.session.current_speech is not None)
        run.session.interrupt()
        await until(lambda: run.session.current_speech is None and clock.waiting is not None)
        await step(run, clock, clock.now() + 18, NUDGE)
        await step(run, clock, clock.now() + 18, SUGGESTION)


async def test_absent_primary_holds_the_ladder_without_stalling_the_loop(
    livekit_server, reset_db_pool, tmp_path, monkeypatch
):
    for key, value in [("URL", "ws_url"), ("API_KEY", "api_key"), ("API_SECRET", "api_secret")]:
        monkeypatch.setenv(f"LIVEKIT_{key}", livekit_server[value])
    guest = uuid.uuid4().hex
    await prepare(guest)
    try:
        async with guidance(livekit_server, tmp_path) as (run, clock):
            await run.connect_member(guest)
            sd = run.session.userdata
            await run.player.disconnect()
            await until(lambda: sd.primary_player_id not in sd.present_member_ids)
            await clock.advance_to(40)
            await asyncio.wait_for(asyncio.sleep(0.1), 5)
            await until(lambda: clock.waiting is not None and clock.waiting > 40)
            assert not queued(run, NUDGE)
    finally:
        await _delete_saved_player(guest)


async def test_reply_restarts_step(livekit_server, reset_db_pool, tmp_path):
    async with guidance(livekit_server, tmp_path) as (run, clock):
        await step(run, clock, 18, NUDGE)
        await clock.advance_to(25)
        original = EpisodeStream._run
        entered, release = asyncio.Event(), asyncio.Event()

        async def hold(stream):
            entered.set()
            await release.wait()
            await original(stream)

        with patch.object(EpisodeStream, "_run", hold):
            reply = run.session.generate_reply(instructions="Describe the changing weather.", tool_choice="none")
            try:
                await asyncio.wait_for(entered.wait(), 6)
                await clock.advance_to(40)
                await until(lambda: clock.waiting is not None and clock.waiting > 40)
                assert not queued(run, SUGGESTION)
            finally:
                release.set()
            await reply
        await until(lambda: run.session.current_speech is None)
        await step(run, clock, 58, SUGGESTION)


async def test_stage_advance_restarts_ladder_after_its_reply(livekit_server, reset_db_pool, tmp_path):
    async with guidance(livekit_server, tmp_path) as (run, clock):
        assert f"advance_quest: {MAIN}" in text_instructions(run.session.current_agent)
        run.model.commands.append(("update_quest", {"quest_id": QUEST, "new_stage_id": 1}))
        await step(run, clock, 18, NUDGE)
        receipt = next(iter(run.model.receipts.values()))
        assert not receipt.is_error and json.loads(receipt.output)["new_stage"] == 1
        await until(
            lambda: f"advance_quest: {NEXT_MAIN}" in text_instructions(run.session.current_agent),
            lambda: "The advanced quest objective never reached the applied warm prompt",
        )
        assert MAIN not in text_instructions(run.session.current_agent)
        progress = await db_quest_queries.get_player_quest(run.player_id, QUEST)
        assert progress is not None and len(progress["completed_stages"]) == 1
        await until(lambda: run.session.current_speech is None and clock.waiting is not None)
        await step(run, clock, 36, NEXT_NUDGE)
        assert not queued(run, SUGGESTION)


@pytest.mark.parametrize("reset", ["player", "solo", "limits", "stage", "handoff", "refused_handoff", "pause"])
async def test_selected_companion_cue_is_revoked(livekit_server, reset_db_pool, tmp_path, reset, monkeypatch):
    async def onboarding(player_id):
        await prepare_persisted_player(player_id, beat=3)
        await start_quest(player_id)

    limits_clock = ManualClock()
    with patch("session_startup.LimitClock", return_value=limits_clock):
        async with (
            AsyncExitStack() as cleanup,
            guidance(
                livekit_server,
                tmp_path,
                prepare_player=onboarding if reset == "solo" else prepare,
                solo=reset == "solo",
            ) as (run, clock),
        ):
            successor = None
            if reset in {"handoff", "refused_handoff"}:
                for key, value in [("URL", "ws_url"), ("API_KEY", "api_key"), ("API_SECRET", "api_secret")]:
                    monkeypatch.setenv(f"LIVEKIT_{key}", livekit_server[value])
                successor = uuid.uuid4().hex
                cleanup.push_async_callback(_delete_saved_player, successor)
                if reset == "refused_handoff":
                    async with episode(
                        livekit_server,
                        tmp_path,
                        player_id=successor,
                        prepare=onboarding,
                        initial_agent="GuidedSceneAgent",
                        preserve=True,
                    ) as guest_run:
                        result = await guest_run.command("advance_guided_beat", {"companion_choice": "soft"})
                        assert result["companion_refusal"]["kind"] == "soft"
                else:
                    await prepare(successor)
                await run.connect_member(successor)
            await step(run, clock, 18, NUDGE)
            entered, release = asyncio.Event(), asyncio.Event()
            publish = background_process.publish_companion_cue

            async def hold(*args):
                entered.set()
                await release.wait()
                await publish(*args)

            with patch("background_process.publish_companion_cue", side_effect=hold):
                try:
                    await clock.advance_to(36)
                    await asyncio.wait_for(entered.wait(), 6)
                    if reset == "limits":
                        await limits_clock.advance_to(300)
                        await until(lambda: run.instructed("Still with me?"))
                        limits = run.session.userdata.limits
                        assert limits is not None and limits.suppressed
                    elif reset == "pause":
                        background = run.session.userdata.background
                        assert background is not None
                        background.pause()
                    elif reset == "stage":
                        run.model.commands.append(("update_quest", {"quest_id": QUEST, "new_stage_id": 1}))
                        await run.session.generate_reply(instructions="Settle the completed quest objective.")
                        receipt = next(iter(run.model.receipts.values()))
                        assert not receipt.is_error and json.loads(receipt.output)["new_stage"] == 1
                    elif successor is not None:
                        host_header = f"AFFORDANCES — host player {run.player_id}"
                        assert host_header in text_instructions(run.session.current_agent)
                        await send_leave(run.player)
                        await until(lambda: run.session.userdata.departure_task is not None)
                        departing = run.session.userdata.departure_task
                        assert departing is not None
                        await departing
                        assert run.session.userdata.primary_player_id == successor
                        prompt = text_instructions(run.session.current_agent)
                        assert f"AFFORDANCES — host player {successor}" in prompt
                        assert host_header not in prompt
                    else:
                        await run.turn("query_info", kind="location", target_id="accord_market_square")
                finally:
                    release.set()
            await until(lambda: run.session.current_speech is None and clock.waiting is not None)
            assert not run.instructed(SUGGESTION)
            if reset == "pause":
                await clock.advance_to(76)
                await until(lambda: clock.waiting is not None and clock.waiting > 76)
                assert not run.instructed(SUGGESTION)
                background = run.session.userdata.background
                assert background is not None
                background.resume()
                await step(run, clock, 94, SUGGESTION)
                return
            if reset == "limits":
                await clock.advance_to(56)
                await until(lambda: clock.waiting is not None and clock.waiting > 56)
                assert len(queued(run, SUGGESTION)) == 1
                await run.turn("query_info", kind="location", target_id="accord_market_square")
            await until(lambda: run.session.current_speech is None)
            await step(run, clock, clock.now() + 18, NEXT_NUDGE if reset == "stage" else NUDGE)
            if reset == "refused_handoff":
                await step(run, clock, clock.now() + 18, POINTER)
                assert not run.instructed(SUGGESTION)


@pytest.mark.parametrize("active", [False, True])
async def test_quest_owns_silence_instead_of_legacy_scene(livekit_server, reset_db_pool, tmp_path, active):
    async def prepare_scene(player_id):
        await saved_rider(player_id)
        if active:
            await start_quest(player_id)

    async with guidance(livekit_server, tmp_path, prepare_player=prepare_scene) as (run, clock):
        await run.turn("query_info", kind="location", target_id="accord_market_square")
        await until(lambda: run.session.current_speech is None)
        scene_hint = "The rider needs a cot."
        wall = time.time()
        with patch("scene_beat_hints.time", side_effect=lambda: wall + clock.now()):
            if active:
                for deadline, text in [(18, NUDGE), (36, SUGGESTION), (54, POINTER), (72, JOURNAL)]:
                    await step(run, clock, deadline, text)
                await clock.advance_to(120)
                await until(lambda: clock.waiting is not None and clock.waiting > 120)
                assert len(run.speeches) == 4
                assert not queued(run, scene_hint)
                assert not queued(run, "idle observation")
            else:
                await clock.advance_to(30)
                await until(lambda: clock.waiting == 60)
                assert not run.speeches
                await clock.advance_to(59.999)
                assert not queued(run, scene_hint)
                await clock.advance_to(60)
                await until(lambda: run.instructed(scene_hint))
                assert len(queued(run, scene_hint)) == 1
                assert len(queued(run, "idle observation")) == 1
                assert not run.instructed("idle observation")


async def test_player_revokes_sdk_queued_guidance(livekit_server, reset_db_pool, tmp_path):
    async with guidance(livekit_server, tmp_path) as (run, clock):
        await step(run, clock, 18, NUDGE)
        session = run.session
        generate = session.generate_reply
        stream_reply = EpisodeStream._run
        entered, release = asyncio.Event(), asyncio.Event()
        handles: list[SpeechHandle] = []

        async def hold_reply(stream):
            if not entered.is_set():
                entered.set()
                await release.wait()
            await stream_reply(stream)

        def enqueue(**kwargs):
            if SUGGESTION in kwargs.get("instructions", ""):
                handles.append(generate(instructions="A passing cart rattles over the stones.", tool_choice="none"))
                handles.append(generate(**kwargs))
                return handles[-1]
            return generate(**kwargs)

        with (
            patch.object(session, "generate_reply", side_effect=enqueue),
            patch.object(EpisodeStream, "_run", hold_reply),
        ):
            try:
                await clock.advance_to(36)
                await asyncio.wait_for(entered.wait(), 6)
                leader, ladder = handles
                assert not ladder.done() and session.current_speech is leader
                run.stt.epoch += 1
                assert run.source is not None
                await play_audio_frames(run.source, PLAYER_TWO_SPEECH.frames()[:150])
                async with asyncio.timeout(6):
                    await until(lambda: ladder.interrupted)
                assert session.current_speech is leader
            finally:
                release.set()
        await until(lambda: session.current_speech is None and clock.waiting is not None)
        # LiveKit can prepare a queued reply while the leading handle still owns playout.
        assert ladder.done() and ladder.interrupted
        await step(run, clock, 54, NUDGE)


async def test_completing_the_final_stage_returns_the_floor_to_legacy_hints(livekit_server, reset_db_pool, tmp_path):
    async def final_stage(player_id):
        await saved_rider(player_id)
        quest = "emris_research"
        await start_quest(player_id, quest)
        sd = SessionData(player_id=player_id, location_id="accord_market_square")
        async with db.transaction() as conn:
            await advance_quest_db(sd, quest, 1, conn=conn)

    async with guidance(livekit_server, tmp_path, prepare_player=final_stage) as (run, clock):
        await run.turn("query_info", kind="location", target_id="accord_market_square")
        await until(lambda: run.session.current_speech is None)
        run.model.commands.append(("update_quest", {"quest_id": "emris_research", "new_stage_id": 2}))
        await step(run, clock, 18, "using this nudge")
        receipt = list(run.model.receipts.values())[-1]
        assert not receipt.is_error and json.loads(receipt.output)["new_stage"] == 2
        assert not await db_quest_queries.get_active_player_quests(run.player_id)
        wall = time.time()
        with patch("scene_beat_hints.time", side_effect=lambda: wall + clock.now()):
            await clock.advance_to(80)
            await until(lambda: run.instructed("The rider needs a cot."))
        assert not queued(run, "offers this suggestion")


async def test_interims_keep_silence_from_expiring_while_the_player_talks(livekit_server, reset_db_pool, tmp_path):
    async with guidance(livekit_server, tmp_path) as (run, clock):
        limits = run.session.userdata.limits
        assert limits is not None and run.source is not None
        run.stt.interim = True
        for spoken_at in (16, 32):
            await clock.advance_to(spoken_at)
            await until(lambda spoken_at=spoken_at: clock.waiting is not None and clock.waiting > spoken_at)
            assert not queued(run, NUDGE)
            previous = limits.last_player
            run.stt.epoch += 1
            await play_audio_frames(run.source, PLAYER_TWO_SPEECH.frames()[:150])
            await until(lambda previous=previous: limits.last_player > previous)
        run.stt.interim = False
        await run.turn("query_info", kind="location", target_id="accord_market_square")
        await until(lambda: run.session.current_speech is None and clock.waiting is not None)
        await step(run, clock, 50, NUDGE)
