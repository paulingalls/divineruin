# proof-family: sessions
"""A stalled goodbye must release the recap and close the voice session."""

import asyncio
import json
import logging

import pytest
from acceptance._livekit_client import register_data_packet_collector
from acceptance.first_episode_harness import until
from acceptance.session_limits_harness import LimitsHarness
from acceptance.test_leave_summary import end_packet

import db
import db_quest_queries


@pytest.mark.asyncio
async def test_stalled_goodbye_saves_recap_and_closes(livekit_server, reset_db_pool, monkeypatch, caplog):
    monkeypatch.setattr("session_end.CLOSING_LINE_SECONDS", 1.0)
    async with LimitsHarness(livekit_server, location="fixture_quay") as harness:
        pid = await harness.player()
        job = await harness.start(pid)
        sd = await job.wait()
        session = job.episode.session
        closed = asyncio.Event()
        session.on("close", lambda _: closed.set())
        queue = asyncio.Queue()
        harness.stack.callback(register_data_packet_collector(job.player, topic="game_events", queue=queue))
        await harness.microphone(job)
        for seconds in range(500, 3600, 500):
            await harness.advance(seconds)
            await harness.speech(job)
        await until(lambda: session.current_speech is None)

        # Hold LiveKit's speech authorization to reproduce a stall without host load.
        activity = session._activity
        assert activity is not None
        silence = activity._user_silence_event
        silence.clear()
        try:
            await harness.advance(3600)
            task = sd.session_end_task
            assert task is not None
            async with asyncio.timeout(20):
                await asyncio.shield(task)
                await closed.wait()
                packet = await end_packet(queue)
        finally:
            silence.set()

        # An unheld goodbye also outlasts the short limit; only a stalled one says nothing.
        closing = [handle for request, handle in harness.handles if "closing line" in request.get("instructions", "")]
        assert [handle.chat_items for handle in closing] == [[]]
        row = await db_quest_queries.get_last_session_summary(pid)
        assert row is not None and row["summary"] == packet["summary"] == "Fresh bells rang."
        raw = await (await db.get_redis()).get(f"session_outcome:{pid}")
        assert raw is not None and json.loads(raw)["state"] == "saved"
        warnings = [
            record.getMessage()
            for record in caplog.records
            if record.name == "divineruin.session_end" and record.levelno == logging.WARNING
        ]
        assert warnings == ["Session closing line dropped: it exceeded the 1-second deadline"]
