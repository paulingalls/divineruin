"""Aelora's craft snapshot through registered creation and worker polling."""

import random
from dataclasses import asdict
from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from _unbound_path_fixtures import world as world
from _zhael_fate_fixtures import game_tools

import async_worker as worker
import db_activity_queries
import db_mutations
import db_queries
import recipes
from activity_templates import build_narration_prompt
from attribute_increase_persistence import patch_player
from db_transactions import write_transaction
from dialogue_parser import Segment
from dispatch_agent import DispatchAgent
from quality_outcomes import get_quality_outcomes

# The shipped aelora craft gift or named engine policy.
pytestmark = pytest.mark.pack_acceptance

BLESSING = {"id": "aelora_craft_blessing", "name": "Craft Blessing", "patron": "aelora"}
BLESSING_HIT_SEED = 4192
BLESSING_MISS_SEED = 118797


async def prepare(world, recipe_id: str, patron: str, level: int, maximum: int) -> None:
    pid = world.ids[0]
    async with write_transaction(world.pool) as conn:
        await patch_player(
            pid,
            {
                "class": "warrior",
                "divine_favor": {"patron": patron, "level": level, "max": maximum},
                "attributes": {"intelligence": 10},
                "proficiencies": ["crafting"],
            },
            conn=conn,
        )
    world.ctx.userdata.party.members[0].patron_id = patron
    recipe = await recipes.get_recipe(recipe_id)
    assert recipe is not None
    await db_mutations.add_player_known_recipe(pid, recipe_id, "test", conn=world.pool)
    for material in recipe["materials"]:
        await db_mutations.add_inventory_item(
            pid, material["material_id"], material["quantity"], tainted=False, conn=world.pool
        )
    if recipe["workspace_required"] == "forge":
        await db_mutations.create_workspace_rental(
            pid, world.ctx.userdata.location_id, "forge", "standing", None, conn=world.pool
        )


async def create(world, recipe_id: str) -> dict:
    call = game_tools(world.ctx.userdata, agent=DispatchAgent())
    result = await call("begin_activity", activity={"kind": "crafting", "recipe_id": recipe_id})
    row = await db_activity_queries.get_activity(result["activity_id"])
    assert row is not None
    return row


def assert_creation(row: dict, bounds: tuple[int, int], tier: str | None) -> None:
    assert (row["duration_min_seconds"], row["duration_max_seconds"]) == bounds
    wait = datetime.fromisoformat(row["resolve_at"]) - datetime.fromisoformat(row["start_time"])
    assert bounds[0] <= wait.total_seconds() <= bounds[1]
    if tier is None:
        assert "craft_blessing" not in row["parameters"]
    else:
        assert row["parameters"]["craft_blessing"] == {**BLESSING, "tier": tier}


async def poll(world, row: dict, seed: int, *, capture_prompt: bool = True) -> tuple[dict, str, random.Random]:
    activity_id = row["id"]
    await world.pool.execute(
        "UPDATE async_activities SET data=jsonb_set(data, '{resolve_at}', to_jsonb($2::text)) WHERE id=$1",
        activity_id,
        "2025-01-01T00:00:00Z",
    )
    rng = random.Random(seed)
    original_due = db_activity_queries.get_due_activities
    original_resolve = worker.resolve_crafting_outcome
    segment = Segment("DM_NARRATOR", "neutral", "The work is finished.")
    prompts = []

    async def due() -> list[dict]:
        return [activity for activity in await original_due() if activity["id"] == activity_id]

    async def resolve(activity: dict, player: dict) -> dict:
        return await original_resolve(activity, player, rng=rng)

    async def narrate(outcome: dict, player: dict, activity: dict) -> tuple[list[Segment], str, str]:
        if capture_prompt:
            prompt, _ = build_narration_prompt(activity["activity_type"], outcome)
            prompts.append(prompt)
        return [segment], segment.text, "Finished."

    tts = AsyncMock()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(db_activity_queries, "get_due_activities", due)
        patch.setattr(worker, "resolve_crafting_outcome", resolve)
        patch.setattr(worker, "generate_activity_narration", narrate)
        patch.setattr(worker, "synthesize_segments", tts)
        for name in (
            "_backfill_progress_snippets",
            "generate_world_news",
            "generate_notification_hook",
            "send_push_notification",
        ):
            patch.setattr(worker, name, AsyncMock())
        await worker.resolve_due_activities()

    saved = await db_activity_queries.get_activity(activity_id)
    assert saved is not None and saved["status"] == "resolved"
    assert saved["narration_text"] == segment.text
    assert saved["narration_segments"] == [asdict(segment)]
    (audio_call,) = tts.await_args_list
    assert audio_call.args[0] == [segment]
    (prompt,) = prompts if capture_prompt else [""]
    return saved["outcome"], prompt, rng


async def set_patron(world, patron: str) -> None:
    player_id = world.ids[0]
    async with write_transaction(world.pool) as conn:
        player = await db_queries.get_player(player_id, conn=conn, for_update=True)
        assert player is not None
        await patch_player(player_id, {"divine_favor": {**player["divine_favor"], "patron": patron}}, conn=conn)


async def blessing_lifecycle(world, seed: int, tier: str) -> None:
    await prepare(world, "wooden_club", "aelora", 0, 100)
    row = await create(world, "wooden_club")
    if seed == BLESSING_HIT_SEED:
        await set_patron(world, "none")
    outcome, prompt, rng = await poll(world, row, seed)
    assert outcome["tier"] == tier
    ctx = outcome["narrative_context"]
    expected_rng = random.Random(seed)
    expected_rng.randint(1, 20)
    if tier == "success":
        expected_rng.random()
    if seed == BLESSING_MISS_SEED:
        assert outcome["bonus_property"] is None
        assert "craft_blessing" not in ctx and "Aelora" not in prompt
    else:
        table = await get_quality_outcomes("weapon")
        assert table is not None
        bonus = expected_rng.choice(table["bonus_properties"])
        assert outcome["bonus_property"] == ctx["bonus_property"] == bonus
        assert bonus["name"] in prompt and bonus["description"] in prompt
        if tier == "success":
            assert ctx["craft_blessing"] == {**BLESSING, "tier": "Acknowledged"}
            assert "Aelora's Craft Blessing" in prompt and "Exceptional touch" not in prompt
        else:
            assert "craft_blessing" not in ctx and "Exceptional touch" in prompt
    assert rng.getstate() == expected_rng.getstate()


SCENARIOS = {
    BLESSING["id"]: (
        "async_rules:resolve_crafting",
        blessing_lifecycle,
        [(BLESSING_HIT_SEED, "success"), (BLESSING_MISS_SEED, "success"), (5, "exceptional")],
    )
}


async def test_unblessed_craft_stays_unblessed_after_pledging(world) -> None:
    await prepare(world, "wooden_club", "none", 0, 100)
    row = await create(world, "wooden_club")
    await set_patron(world, "aelora")
    outcome, prompt, rng = await poll(world, row, 36)
    assert outcome["tier"] == "success" and outcome["bonus_property"] is None
    assert "craft_blessing" not in outcome["narrative_context"] and "Aelora" not in prompt
    expected_rng = random.Random(36)
    expected_rng.randint(1, 20)
    assert rng.getstate() == expected_rng.getstate()
