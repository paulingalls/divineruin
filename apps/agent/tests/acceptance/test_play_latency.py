# proof-family: sessions
import asyncio
import time
from uuid import uuid4

import pytest
from acceptance.first_episode_harness import EpisodeModel
from acceptance.multiplayer_voice.test_guest_leaves import ToneTTS
from acceptance.play_event_rows import ledger_rows, registered_ledger_session
from acceptance.seeds import seed_player
from livekit import rtc
from livekit.agents import Agent, AgentSession, llm, room_io
from livekit.agents.types import NOT_GIVEN
from livekit.agents.voice.io import AudioOutput, AudioOutputCapabilities
from sample_fixtures import make_context

import db
from session_startup import start_session


class LocalPlayback(AudioOutput):
    def __init__(self) -> None:
        super().__init__(
            label="local playback",
            sample_rate=24000,
            next_in_chain=None,
            capabilities=AudioOutputCapabilities(pause=False),
        )
        self.starts: list[float] = []
        self.position = 0.0

    async def capture_frame(self, frame: rtc.AudioFrame) -> None:
        await super().capture_frame(frame)
        if not self.position:
            started = time.time()
            self.starts.append(started)
            self.on_playback_started(created_at=started)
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


async def test_reply_records_playback_start(latency_player):
    pool, player, userdata = latency_player
    playback = LocalPlayback()
    async with registered_ledger_session(pool, userdata) as session_id:
        async with AgentSession(llm=EpisodeModel([]), tts=ToneTTS(), max_tool_steps=5) as session:
            session.output.audio = playback
            await start_session(
                NOT_GIVEN, session, Agent(instructions="Answer briefly."), userdata, room_io.RoomOptions()
            )
            stopped = time.time()
            await asyncio.sleep(0.1)
            await session.generate_reply(
                user_input=llm.ChatMessage(
                    role="user", content=["What is ahead?"], metrics={"stopped_speaking_at": stopped}
                ),
                input_modality="audio",
            )

    assert len(playback.starts) == 1
    [(link, event)] = await ledger_rows(pool, player, "latency")
    assert link == session_id
    assert event["agent_type"] == "Agent"
    assert event["outcome"] == "spoken"
    assert float(event["duration_ms"]) == pytest.approx((playback.starts[0] - stopped) * 1000, abs=10)
