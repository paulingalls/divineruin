import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
from _training_cycle_fixtures import start_program, training_location
from acceptance.seeds import seed_player
from livekit.agents import AgentSession

from background_process import BackgroundProcess
from dispatch_agent import DispatchAgent
from session_data import SessionData


@pytest.fixture
async def player_with_long_history(dev_db_pool: asyncpg.Pool) -> AsyncIterator[tuple[str, dict]]:
    player_id = f"test_player_{uuid.uuid4().hex}"
    await seed_player(dev_db_pool, player_id=player_id, location_id=training_location())
    try:
        first = datetime(2020, 1, 1, tzinfo=UTC)
        for index in range(50):
            await dev_db_pool.execute(
                """INSERT INTO training_activities
                   (id, player_id, activity_type, state, data, created_at)
                   VALUES ($1, $2, 'technique_base', 'complete', '{}'::jsonb, $3)""",
                f"history_{uuid.uuid4().hex}",
                player_id,
                first + timedelta(seconds=index),
            )
        yield player_id, await start_program(player_id)
    finally:
        await dev_db_pool.execute("DELETE FROM training_activities WHERE player_id = $1", player_id)
        await dev_db_pool.execute("DELETE FROM players WHERE player_id = $1", player_id)


async def test_warm_layer_surfaces_running_cycle_beyond_fifty_completed(
    player_with_long_history: tuple[str, dict],
) -> None:
    player_id, cycle = player_with_long_history
    userdata = SessionData(player_id=player_id, location_id=training_location())
    session = AgentSession(userdata=userdata)
    dispatch = DispatchAgent()
    session.update_agent(dispatch)
    process = BackgroundProcess(session, userdata)
    try:
        await process.refresh_companion_context()
        instructions = dispatch.instructions
        assert isinstance(instructions, str)
        assert (
            f"Player {player_id}\nACTIVE TRAINING\n"
            f"- {cycle['program_name']} (id: {cycle['activity_id']}) — running_first_half"
        ) in instructions.split("\n\n")
    finally:
        await session.aclose()
