"""Drive stored training cycles through their registered verbs and worker."""

from unittest.mock import AsyncMock, patch

import asyncpg
from _kismet_fate_fixtures import game_tools
from pack_files import selected_combat_world
from sample_fixtures import make_context

import async_worker_training as worker
import db_training
from dispatch_agent import DispatchAgent

DUE = "UPDATE training_activities SET transition_at = date_trunc('milliseconds', NOW()) - INTERVAL '1 second' WHERE id = $1"


def training_location() -> str:
    return selected_combat_world("fixture_training_yard", "accord_training_hall")


async def start_program(
    player: str,
    program_id: str = "combat_basics",
    *,
    spell_id: str | None = None,
    location_id: str | None = None,
) -> dict:
    if location_id is None:
        location_id = training_location()
    context = make_context(player, location_id=location_id)
    call = game_tools(context.userdata, agent=DispatchAgent())
    activity = {"kind": "training", "program_id": program_id}
    if spell_id is not None:
        activity["spell_id"] = spell_id
    return await call("begin_activity", activity=activity)


async def choose_training(player: str, activity_id: str, decision: str) -> dict:
    call = game_tools(make_context(player).userdata, agent=DispatchAgent())
    return await call("resolve_activity", kind="training", id=activity_id, decision=decision)


async def reach_midpoint(pool: asyncpg.Pool, activity_id: str) -> dict:
    await pool.execute(DUE, activity_id)
    actual_due = db_training.get_due_training_transitions

    async def due_for_cycle() -> list[dict]:
        return [row for row in await actual_due() if row["id"] == activity_id]

    with (
        patch.object(db_training, "get_due_training_transitions", due_for_cycle),
        patch.object(worker, "send_push_notification", new_callable=AsyncMock),
    ):
        assert await worker.advance_training_cycles() == 1
    row = await db_training.get_training_activity(activity_id, conn=pool)
    assert row is not None and row["state"] == "awaiting_decision"
    return row
