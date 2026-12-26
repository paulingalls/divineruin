# proof-family: sessions
import asyncio
import json
import time
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from _kismet_fate_fixtures import game_tools
from acceptance.play_event_rows import ledger_rows, refuse_ledger_insert, registered_ledger_session
from acceptance.seeds import seed_player
from livekit.agents.llm import ToolError
from sample_fixtures import make_context

import db
import db_activity_queries
import db_mutations_divine
import play_event_writer
import play_events
from db_errors import DatabaseConnectionError, DatabaseIntegrityError, DatabaseTimeoutError
from movement_tools import move_player
from session_tools import record_story_moment


@pytest.fixture
async def tool_session(reset_db_pool):
    pool = await db.get_pool()
    player = await seed_player(pool, player_id=f"ledger_{uuid4().hex}", location_id="fixture_path")
    session = make_context(player, location_id="fixture_path").userdata
    try:
        yield pool, player, session, game_tools(session, record_story_moment)
    finally:
        await pool.execute("DELETE FROM players WHERE player_id=$1", player)


async def test_registered_tool_records_only_observation(tool_session, monkeypatch):
    pool, player, session, call = tool_session
    original_save = db_mutations_divine.save_story_moment
    unexpected = RuntimeError("private unexpected failure")
    saves = []
    inner_ms = 0.0

    async def save(**fields):
        nonlocal inner_ms
        saves.append(fields["description"])
        if len(saves) == 2:
            raise unexpected
        started = time.monotonic()
        await asyncio.sleep(0.01)
        await original_save(**fields)
        inner_ms = (time.monotonic() - started) * 1000

    monkeypatch.setattr(db_mutations_divine, "save_story_moment", save)
    async with registered_ledger_session(pool, session) as session_id:
        started = time.monotonic()
        receipt = await call("record_story_moment", moment_key="combat", description="private victory description")
        outer_ms = (time.monotonic() - started) * 1000
        assert receipt["recorded"] and receipt["moment_key"] == "combat" and receipt["image_url"]
        with pytest.raises(ToolError, match="private-invalid-key"):
            await call("record_story_moment", moment_key="private-invalid-key", description="")
        with pytest.raises(RuntimeError) as failure:
            await call("record_story_moment", moment_key="god_contact", description="private failed description")
        assert failure.value is unexpected

        for error, classification in (
            (DatabaseTimeoutError("private query failure", TimeoutError()), DatabaseTimeoutError),
            (ConnectionError("private network failure"), DatabaseConnectionError),
            (json.JSONDecodeError("private invalid row", "", 0), DatabaseIntegrityError),
        ):
            monkeypatch.setattr(db_activity_queries, "count_session_story_moments", AsyncMock(side_effect=error))
            with pytest.raises(ToolError, match=classification("query", error).user_message):
                await call("record_story_moment", moment_key="god_contact", description="private query description")

    assert saves == ["private victory description", "private failed description"]
    rows = await ledger_rows(pool, player, "tool")
    assert [event["outcome"] for _, event in rows] == ["ok", "refused", "raised", "raised", "raised", "raised"]
    assert inner_ms <= rows[0][1]["duration_ms"] <= outer_ms
    for link, event in rows:
        assert link == session_id
        assert event == {
            "name": "record_story_moment",
            "outcome": event["outcome"],
            "duration_ms": event["duration_ms"],
        }


async def test_blocked_movement_is_a_returned_refusal(tool_session):
    pool, player, session, _ = tool_session
    call = game_tools(session, move_player)
    async with registered_ledger_session(pool, session) as session_id:
        receipt = await call("move_player", destination_id="fixture_tide_pier")
        assert receipt == {
            "blocked": True,
            "destination": "fixture_tide_pier",
            "message": "The pier gate rattles in its lock.",
        }
    assert [(link, event["name"], event["outcome"]) for link, event in await ledger_rows(pool, player, "tool")] == [
        (session_id, "move_player", "refused")
    ]


@pytest.mark.parametrize("release_on_close", [True, False], ids=["flush", "timeout"])
async def test_stalled_ledger_stays_off_tool_path(tool_session, monkeypatch, caplog, release_on_close):
    pool, player, session, call = tool_session
    entered, release, finish_calls = asyncio.Event(), asyncio.Event(), asyncio.Event()
    append = play_events.append_for_session

    async def stalled_insert(conn, session_id, actor, kind, data):
        if kind == "tool":
            entered.set()
            await release.wait()
        await append(conn, session_id, actor, kind, data)

    monkeypatch.setattr(play_events, "append_for_session", stalled_insert)

    if not release_on_close:
        monkeypatch.setattr(play_event_writer, "DRAIN_TIMEOUT_SECONDS", 0.05)

    async def play():
        async with registered_ledger_session(pool, session) as session_id:
            assert (await call("record_story_moment", moment_key="combat", description="first"))["recorded"]
            await entered.wait()
            with pytest.raises(ToolError, match="Invalid moment_key"):
                await call("record_story_moment", moment_key="unknown", description="second")
            finish_calls.set()
        return session_id

    closing = asyncio.create_task(play())
    try:
        async with asyncio.timeout(1):
            await finish_calls.wait()
        if release_on_close:
            done, _ = await asyncio.wait({closing}, timeout=0.05)
            assert not done
            release.set()
        session_id = await asyncio.wait_for(closing, 1)
    finally:
        release.set()
        if not closing.done():
            closing.cancel()
            await asyncio.gather(closing, return_exceptions=True)

    assert await pool.fetchval("SELECT ended_at FROM sessions WHERE session_id=$1", session_id) is not None
    events = await ledger_rows(pool, player, "tool")
    losses = [record.message for record in caplog.records if record.name == "divineruin.play_event_writer"]
    if release_on_close:
        assert [(link, event["outcome"]) for link, event in events] == [(session_id, "ok"), (session_id, "refused")]
        assert losses == []
    else:
        assert events == []
        assert losses == [f"Dropped 2 pending play events for session {session_id}"]


async def test_database_rejects_observation_without_changing_receipt(tool_session, caplog):
    pool, player, session, call = tool_session
    async with refuse_ledger_insert(pool, player, "tool"), registered_ledger_session(pool, session) as session_id:
        receipt = await call("record_story_moment", moment_key="combat", description="still recorded")
        assert receipt["recorded"] and receipt["moment_key"] == "combat"

    assert await ledger_rows(pool, player, "tool") == []
    assert [record.message for record in caplog.records if record.name == "divineruin.play_event_writer"] == [
        f"Failed to write tool event for session {session_id} (CheckViolationError)"
    ]
