# proof-family: sessions
import asyncio
import json
import logging
import time
from collections.abc import AsyncIterable, AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager, nullcontext
from dataclasses import replace
from typing import cast
from uuid import uuid4

import pytest
from acceptance.first_episode_harness import EpisodeModel, until
from acceptance.multiplayer_voice._harness import PLAYER_TWO_SPEECH, MultiplayerVoiceHarness
from acceptance.multiplayer_voice.test_guest_leaves import ToneTTS
from acceptance.multiplayer_voice.test_host_handoff import LocalSTT
from acceptance.play_event_rows import ledger_rows, refuse_ledger_insert, registered_ledger_session
from acceptance.seeds import seed_player
from livekit import rtc
from livekit.agents import Agent, AgentSession, ModelSettings, llm, room_io
from livekit.agents.types import NOT_GIVEN
from livekit.agents.voice.io import AudioInput, AudioOutput, AudioOutputCapabilities
from sample_fixtures import make_context

import db
import db_content_queries
import play_event_writer
import play_events
from base_agent import BaseGameAgent
from card_tap_handler import CardTapHandler
from combat_agent import CombatAgent
from dispatch_agent import DispatchAgent
from mode_tools import enter_mode
from multiplayer_input import MultiplayerInput
from participant_lifecycle import PartyLifecycle, _setup_party_join
from session_data import CreationState, SessionData
from session_startup import gameplay_room_options, start_session
from speech_delivery import deliver_speech

logger = logging.getLogger(__name__)


class LocalPlayback(AudioOutput):
    def __init__(self, *, tail_delay: float = 0) -> None:
        super().__init__(
            label="local playback",
            sample_rate=24000,
            next_in_chain=None,
            capabilities=AudioOutputCapabilities(pause=False),
        )
        self.starts: list[float] = []
        self.position = 0.0
        self.tail_delay = tail_delay
        self.tail_held = False

    async def capture_frame(self, frame: rtc.AudioFrame) -> None:
        await super().capture_frame(frame)
        if not self.position:
            started = time.time()
            self.starts.append(started)
            self.on_playback_started(created_at=started)
        elif self.tail_delay and not self.tail_held:
            await asyncio.sleep(self.tail_delay)
            self.tail_held = True
        self.position += frame.duration

    def flush(self) -> None:
        super().flush()
        if self.position:
            self.on_playback_finished(playback_position=self.position, interrupted=False)
            self.position = 0.0

    def clear_buffer(self) -> None:
        super().flush()
        if self.position:
            self.on_playback_finished(playback_position=self.position, interrupted=True)
            self.position = 0.0


@pytest.fixture
async def latency_player(reset_db_pool):
    pool = await db.get_pool()
    player = await seed_player(pool, player_id=f"latency_{uuid4().hex}", location_id="fixture_path")
    try:
        yield pool, player, make_context(player, location_id="fixture_path").userdata
    finally:
        await pool.execute("DELETE FROM players WHERE player_id=$1", player)


@asynccontextmanager
async def local_session(
    userdata: SessionData,
    playback: LocalPlayback,
    agent: Agent | None = None,
    *,
    model: EpisodeModel | None = None,
    stt: LocalSTT | None = None,
    microphone: AudioInput | None = None,
) -> AsyncIterator[AgentSession]:
    async with AgentSession(
        userdata=userdata, llm=model or EpisodeModel([]), stt=stt or NOT_GIVEN, tts=ToneTTS(), max_tool_steps=5
    ) as session:
        session.output.audio = playback
        session.input.audio = microphone
        await start_session(
            NOT_GIVEN, session, agent or Agent(instructions="Answer briefly."), userdata, room_io.RoomOptions()
        )
        yield session


@pytest.mark.parametrize(
    ("preamble", "proactive"),
    [(None, False), ("Let us see.", False), (None, True)],
    ids=["silent_tool", "preamble", "proactive_line_during_tool"],
)
async def test_reply_records_playback_start(latency_player, monkeypatch, preamble, proactive):
    pool, player, userdata = latency_player
    playback = LocalPlayback()
    model = EpisodeModel([("enter_mode", {"mode": "dispatch", "encounter_id": ""})])
    model.preamble = preamble
    entered, release = asyncio.Event(), asyncio.Event()
    location_region = db_content_queries.get_location_region_type

    async def hold_location_lookup(location_id: str) -> str:
        entered.set()
        await release.wait()
        return await location_region(location_id)

    # The owned dispatch-entry tap routes only room data. This local session has no room.
    monkeypatch.setattr("dispatch_agent.DispatchAgent._enter", BaseGameAgent._enter)
    monkeypatch.setattr(db_content_queries, "get_location_region_type", hold_location_lookup)
    agent = Agent(instructions="Answer briefly.", tools=[enter_mode])
    async with registered_ledger_session(pool, userdata) as session_id:
        async with local_session(userdata, playback, agent, model=model) as session:
            stopped = time.time()
            await asyncio.sleep(0.1)
            reply = session.generate_reply(
                user_input=llm.ChatMessage(
                    role="user", content=["Help me train."], metrics={"stopped_speaking_at": stopped}
                ),
                input_modality="audio",
            )
            try:
                await asyncio.wait_for(entered.wait(), 5)
                if preamble:
                    await until(lambda: len(playback.starts) == 1)
                else:
                    assert not playback.starts
                if proactive:
                    await asyncio.wait_for(deliver_speech(session, "Describe the tide.", logger, "proactive line"), 5)
                    assert len(playback.starts) == 1
                await asyncio.sleep(0.2)
                released_at = time.time()
            finally:
                release.set()
            await asyncio.wait_for(reply, 5)
            assert isinstance(session.current_agent, DispatchAgent)

    outputs = [item for item in reply.chat_items if isinstance(item, llm.FunctionCallOutput)]
    assert len(outputs) == 1 and json.loads(outputs[0].output) == {"status": "entered_dispatch"}
    assert len(playback.starts) == (2 if preamble or proactive else 1)
    reply_started = playback.starts[1 if proactive else 0]
    assert (reply_started < released_at) == bool(preamble)
    [(link, event)] = await ledger_rows(pool, player, "latency")
    assert link == session_id
    assert event["agent_type"] == "Agent"
    assert event["outcome"] == "spoken"
    assert float(event["duration_ms"]) == pytest.approx((reply_started - stopped) * 1000, abs=10)


async def test_only_real_replies_get_latency_rows(latency_player):
    pool, player, userdata = latency_player
    playback = LocalPlayback()
    agent = GatedSpeechAgent()
    async with registered_ledger_session(pool, userdata) as session_id:
        async with local_session(userdata, playback, agent) as session:
            stopped = time.time()
            spoken = llm.ChatMessage(
                role="user", content=["Can you hear me?"], metrics={"stopped_speaking_at": stopped}
            )
            reply = session.generate_reply(user_input=spoken, input_modality="audio")
            await asyncio.wait_for(agent.synthesis_started.wait(), 5)
            reply.interrupt(force=True)
            await asyncio.wait_for(reply, 5)
            assert not playback.starts

            agent.release.set()
            await deliver_speech(session, "Describe the rising tide.", logger, "proactive line")
            assert len(playback.starts) == 1

            agent.synthesis_started.clear()
            agent.release.clear()
            userdata.creation_state = CreationState()
            taps = CardTapHandler(rtc.Room(), session, userdata)
            assert taps._handle({"type": "creation_card_tap", "card_id": "none", "category": "deity"}, player)
            await asyncio.wait_for(agent.synthesis_started.wait(), 5)
            tap_reply = session.current_speech
            assert tap_reply is not None
            tap_reply.interrupt(force=True)
            await asyncio.wait_for(tap_reply, 5)
            assert len(playback.starts) == 1
            agent.release.set()

            agent.fail = True
            failed = await session.generate_reply(user_input="I am speaking.", input_modality="audio")
            assert not failed.interrupted
            assert len(playback.starts) == 1
            agent.fail = False

            agent.skip_frames = True
            silent = await session.generate_reply(user_input="An unheard reply.", input_modality="audio")
            assert not silent.interrupted and len(playback.starts) == 1
            agent.skip_frames = False

            session.output.audio = None
            text_reply = await session.generate_reply(user_input="A reply without a speaker.", input_modality="audio")
            assert any(isinstance(item, llm.ChatMessage) and item.role == "assistant" for item in text_reply.chat_items)
            session.output.audio = playback

            stopped = time.time()
            playback.tail_delay = 0.45
            late = session.generate_reply(
                user_input=llm.ChatMessage(
                    role="user", content=["Can you hear me now?"], metrics={"stopped_speaking_at": stopped}
                ),
                input_modality="audio",
            )
            await until(lambda: len(playback.starts) == 2)
            late.interrupt(force=True)
            await asyncio.wait_for(late, 5)
            assert late.interrupted and not playback.tail_held

    [early_row, (late_link, late_event)] = await ledger_rows(pool, player, "latency")
    assert early_row == (session_id, {"agent_type": "GatedSpeechAgent", "outcome": "interrupted", "stages_ms": {}})
    assert late_link == session_id
    assert late_event["outcome"] == "spoken"
    assert float(late_event["duration_ms"]) == pytest.approx((playback.starts[-1] - stopped) * 1000, abs=10)


class GatedSpeechAgent(Agent):
    def __init__(self) -> None:
        super().__init__(instructions="Answer briefly.")
        self.synthesis_started = asyncio.Event()
        self.release = asyncio.Event()
        self.fail = False
        self.skip_frames = False

    async def tts_node(self, text: AsyncIterable[str], model_settings: ModelSettings) -> AsyncIterator[rtc.AudioFrame]:
        self.synthesis_started.set()
        await self.release.wait()
        if self.fail:
            raise RuntimeError("fixture synthesis failed")
        if self.skip_frames:
            return
        async for frame in Agent.default.tts_node(self, text, model_settings):
            yield frame


@pytest.mark.parametrize("failure", ["TimeoutError", "CheckViolationError"])
async def test_ledger_failure_leaves_playback_available(latency_player, monkeypatch, caplog, failure):
    pool, player, userdata = latency_player
    playback = LocalPlayback()
    entered = asyncio.Event()
    original = play_events.append_for_session
    first = True

    async def stall_first(conn, session_id, actor, kind, data):
        nonlocal first
        if kind == "latency" and first:
            first = False
            entered.set()
            await asyncio.Event().wait()
        await original(conn, session_id, actor, kind, data)

    refuse = failure == "CheckViolationError"
    if not refuse:
        monkeypatch.setattr(play_events, "append_for_session", stall_first)
        monkeypatch.setattr(play_event_writer, "WRITE_TIMEOUT_SECONDS", 1)
    refused = refuse_ledger_insert(pool, player, "latency") if refuse else nullcontext()
    async with refused, registered_ledger_session(pool, userdata) as session_id:
        async with local_session(userdata, playback) as session:
            await session.generate_reply(user_input="First question.", input_modality="audio")
            assert len(playback.starts) == 1
            if not refuse:
                await asyncio.wait_for(entered.wait(), 3)
                await session.generate_reply(user_input="Second question.", input_modality="audio")
                assert len(playback.starts) == 2
                assert not writer_diagnostics(caplog), "second reply waited for the stalled write"

    assert writer_diagnostics(caplog) == [f"Failed to write latency event for session {session_id} ({failure})"]
    rows = await ledger_rows(pool, player, "latency")
    assert len(rows) == (0 if refuse else 1)


def writer_diagnostics(caplog):
    return [record.message for record in caplog.records if record.name == "divineruin.play_event_writer"]


class RecordedMicrophone(AudioInput):
    def __init__(self) -> None:
        super().__init__(label="recorded player microphone")
        self.frames: asyncio.Queue[rtc.AudioFrame] = asyncio.Queue()

    async def __anext__(self) -> rtc.AudioFrame:
        return await self.frames.get()

    async def speak(self) -> float:
        frames = PLAYER_TWO_SPEECH.frames()
        for frame in frames:
            self.frames.put_nowait(frame)
            await asyncio.sleep(frame.duration)
        source_end = time.time() - trailing_silence(frames)
        for _ in range(60):
            self.frames.put_nowait(rtc.AudioFrame.create(16000, 1, 320))
            await asyncio.sleep(0.02)
        return source_end


def trailing_silence(frames: list[rtc.AudioFrame]) -> float:
    seconds = 0.0
    for frame in reversed(frames):
        if max(abs(sample) for sample in frame.data) > 125:
            return seconds
        seconds += frame.duration
    raise ValueError("The recorded microphone fixture has no audible speech")


async def test_solo_microphone_uses_sdk_end_of_speech(latency_player):
    pool, player, userdata = latency_player
    playback, microphone = LocalPlayback(), RecordedMicrophone()
    async with registered_ledger_session(pool, userdata) as session_id:
        async with local_session(userdata, playback, stt=LocalSTT(), microphone=microphone) as session:
            source_end = await microphone.speak()
            await until(lambda: playback.starts and session.current_speech is None)
            [user] = [
                item for item in session.history.items if isinstance(item, llm.ChatMessage) and item.role == "user"
            ]
            stopped_at = user.metrics.get("stopped_speaking_at")
            assert stopped_at is not None

    [(link, event)] = await ledger_rows(pool, player, "latency")
    assert link == session_id
    assert event["outcome"] == "spoken"
    assert source_end < playback.starts[0]
    assert float(event["duration_ms"]) == pytest.approx((playback.starts[0] - stopped_at) * 1000, abs=10)


class DelayedTurnAgent(Agent):
    async def on_user_turn_completed(self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage) -> None:
        await asyncio.sleep(0.05)
        await super().on_user_turn_completed(turn_ctx, new_message)


@pytest.mark.parametrize(
    ("guest_turn", "report_stop_time"),
    [(True, True), (False, True), (True, False)],
    ids=["guest", "combat", "unmeasured"],
)
async def test_gameplay_reply_uses_timing_before_the_authenticated_handoff(
    livekit_server, reset_db_pool, monkeypatch, guest_turn, report_stop_time
):
    harness = MultiplayerVoiceHarness(livekit_server)
    host, guest = harness.player_one_identity, harness.player_two_identity
    speaker, other = (guest, host) if guest_turn else (host, guest)
    agent = DelayedTurnAgent(instructions="Answer briefly.") if guest_turn else CombatAgent()
    pool = await db.get_pool()
    for player in (host, guest):
        await seed_player(pool, player_id=player, location_id="fixture_path")
    userdata = make_context(host, location_id="fixture_path").userdata
    playback = LocalPlayback(tail_delay=0.45)
    session = AgentSession(userdata=userdata, llm=EpisodeModel([]), tts=ToneTTS(), max_tool_steps=5)
    session.output.audio = playback
    monkeypatch.setattr("base_agent._make_tts", lambda **kwargs: ToneTTS())
    lifecycle: PartyLifecycle | None = None

    async def prepare(room):
        nonlocal lifecycle
        userdata.room = room
        lifecycle = _setup_party_join(room, userdata)
        cleanup.push_async_callback(lifecycle.aclose)
        cleanup.push_async_callback(session.aclose)
        options = gameplay_room_options(userdata)
        options.audio_output = False
        await start_session(room, session, agent, userdata, options)
        return lifecycle.authorize

    try:
        async with registered_ledger_session(pool, userdata) as session_id, AsyncExitStack() as cleanup:
            cleanup.push_async_callback(harness.aclose)
            await harness.start(prepare, recognizer_factory=LocalSTT)
            active_lifecycle = cast(PartyLifecycle | None, lifecycle)
            assert active_lifecycle is not None and harness.manager is not None
            receive = harness.manager.receive
            handoffs = []

            async def hold_handoff():
                transcript = await receive()
                held_at = time.monotonic()
                await asyncio.sleep(0.45)
                handoffs.append((transcript, time.monotonic() - held_at, time.time()))
                if not report_stop_time:
                    metrics = transcript.metrics.copy()
                    del metrics["stopped_speaking_at"]
                    return replace(transcript, metrics=metrics)
                return transcript

            monkeypatch.setattr(harness.manager, "receive", hold_handoff)
            consumer = MultiplayerInput(harness.manager, active_lifecycle, session, userdata)
            cleanup.push_async_callback(consumer.aclose)
            consumer.start()
            trace = await harness.play(speaker, PLAYER_TWO_SPEECH)
            await until(lambda: playback.starts and session.current_speech is None)
            wall_source_end = time.time() - (time.monotonic() - trace.speech_end)
            wall_source_end -= trailing_silence(PLAYER_TWO_SPEECH.frames())
            [(transcript, held_seconds, forwarded_at)] = handoffs
            assert transcript.participant_identity == speaker
            assert held_seconds >= 0.4 and playback.starts[0] >= forwarded_at

        assert await ledger_rows(pool, other, "latency") == []
        [(link, event)] = await ledger_rows(pool, speaker, "latency")
        assert link == session_id
        assert event["agent_type"] == type(agent).__name__
        assert playback.tail_held
        if not report_stop_time:
            assert event["outcome"] == "unmeasured"
            assert "duration_ms" not in event
            return
        assert event["outcome"] == "spoken"
        assert float(event["duration_ms"]) == pytest.approx((playback.starts[0] - wall_source_end) * 1000, abs=225)
        metrics = transcript.metrics
        assert float(event["duration_ms"]) == pytest.approx(
            (playback.starts[0] - metrics["stopped_speaking_at"]) * 1000, abs=10
        )
        for stage in ("end_of_turn_delay", "transcription_delay"):
            assert float(event["stages_ms"][stage]) == pytest.approx(metrics[stage] * 1000)
        assert event["stages_ms"]["on_user_turn_completed_delay"] >= (50 if guest_turn else 0)
        assert event["stages_ms"]["llm_node_ttft"] >= 0
        assert event["stages_ms"]["playback_latency"] >= 0
    finally:
        await pool.execute("DELETE FROM players WHERE player_id=ANY($1::text[])", [host, guest])
