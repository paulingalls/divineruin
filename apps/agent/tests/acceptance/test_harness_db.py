# proof-family: operations
"""Check active training selection on the migrated acceptance database."""

from unittest.mock import AsyncMock

import pytest
from _training_cycle_fixtures import DUE, choose_training, reach_midpoint, start_program, training_location
from acceptance.seeds import clear_training_activities, seed_player

import async_worker_training as worker
import db
import db_training
from dialogue_parser import Segment


async def test_active_training_query_excludes_completed_rows(
    reset_db_pool: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool = await db.get_pool()
    player = "player_harness_db"
    await seed_player(pool, player_id=player, location_id=training_location())
    await clear_training_activities(pool, player)
    completed = (await start_program(player))["activity_id"]
    await reach_midpoint(pool, completed)
    await choose_training(player, completed, "aggressive")
    await pool.execute(DUE, completed)
    segment = Segment("DM_NARRATOR", "neutral", "The guild hall falls quiet.")
    monkeypatch.setattr(
        worker, "generate_activity_narration", AsyncMock(return_value=([segment], segment.text, "Training done."))
    )
    monkeypatch.setattr(worker, "synthesize_segments", AsyncMock())
    monkeypatch.setattr(worker, "send_push_notification", AsyncMock())
    monkeypatch.setattr(worker, "generate_notification_hook", AsyncMock(return_value="Training done."))
    assert await worker.advance_training_cycles() == 1

    running = (await start_program(player))["activity_id"]
    rows = await db_training.get_player_active_training_activities(player)
    assert [row["id"] for row in rows] == [running]
    history = await db_training.get_player_training_activities(player)
    assert {row["id"]: row["state"] for row in history} == {
        completed: "complete",
        running: "running_first_half",
    }
