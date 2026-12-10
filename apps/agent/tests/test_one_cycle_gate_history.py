import json
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from _training_cycle_fixtures import start_program
from guest_downtime import seam

pytestmark = pytest.mark.shipped_pack_pending


@pytest.fixture
async def player_with_long_history(dev_db_pool):
    player_id = f"test_player_{uuid.uuid4().hex}"
    await dev_db_pool.execute(
        "INSERT INTO players (player_id, data) VALUES ($1, $2::jsonb)",
        player_id,
        json.dumps({"player_id": player_id, "name": "Historian", "class": "warrior", "level": 5}),
    )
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
        await start_program(player_id)
        yield player_id
    finally:
        await dev_db_pool.execute("DELETE FROM training_activities WHERE player_id = $1", player_id)
        await dev_db_pool.execute("DELETE FROM players WHERE player_id = $1", player_id)


@pytest.mark.asyncio
async def test_warm_layer_surfaces_running_cycle_beyond_fifty_completed(player_with_long_history):
    from unittest.mock import patch

    from background_process import BackgroundProcess
    from session_data import SessionData

    player_id = player_with_long_history
    session = SessionData(player_id=player_id, location_id="accord_guild_hall")
    process = BackgroundProcess(session=seam(), session_data=session)
    with (
        patch("background_process.db_queries.get_player", new_callable=AsyncMock, return_value=None),
        patch("background_process.db_activity_queries.get_player_activities", new_callable=AsyncMock, return_value=[]),
        patch("background_process.db_queries.get_active_player_quests", new_callable=AsyncMock, return_value=[]),
        patch("background_process.db_content_queries.get_location", new_callable=AsyncMock, return_value=None),
        patch("background_process.db_queries.get_npcs_at_location", new_callable=AsyncMock, return_value=[]),
        patch("background_process.build_warm_layer", new_callable=AsyncMock, return_value="warm") as build,
        patch.object(process, "_apply_warm", new_callable=AsyncMock),
    ):
        await process._rebuild_warm_layer()
    assert build.await_args is not None
    active = build.await_args.kwargs["training"]
    assert len(active) == 1
    assert active[0]["state"] == "running_first_half"
    assert active[0]["player_id"] == player_id
