# proof-family: progression
"""Use unmet requirements alongside failed co-location so the winning refusal proves ordering."""

from __future__ import annotations

import json

import pytest
from acceptance.seeds import seed_mentor_training_gates, seed_warrior_owning_base
from livekit.agents.llm import ToolError
from sample_fixtures import make_context

import abilities
import ability_variants
import aethos_clock
import db
import db_training
import mentor_variant_progress
import mentor_variant_tools

_BASE = "warrior_cleaving_blow"
_WIDE = "fixture_wide_swing"
_MENTOR = "fixture_mentor"
_AT_MENTOR = "fixture_training_yard"
_AWAY = "fixture_quay"


async def _load_catalogs() -> None:
    await abilities.load_abilities()
    await ability_variants.load_ability_variants()
    assert abilities.is_loaded() and ability_variants.is_loaded()


async def _training_activities(pool, player_id: str) -> list[dict]:
    return await db_training.get_player_training_activities(player_id, state=None, conn=pool)


@pytest.mark.asyncio
async def test_gates_met_starts_training(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    pid = "cap_gate_met"
    await seed_warrior_owning_base(pool, pid, _BASE, location_id=_AT_MENTOR)
    await seed_mentor_training_gates(pool, pid, _MENTOR)  # friendly, 50 gold, Athletics: Trained
    await _load_catalogs()

    ctx = make_context(player_id=pid, location_id=_AT_MENTOR)
    started = json.loads(await mentor_variant_tools._learn_variant_impl(ctx, _WIDE))
    assert started["training_started"] == _WIDE

    # Loop entered: the progress row is seeded at 0 (the full unlock is the M9 capstone's job).
    progress = await mentor_variant_progress.get_learning_progress(pid, _WIDE, conn=pool)
    assert progress is not None and progress["cycles_completed"] == 0


@pytest.mark.asyncio
async def test_absent_mentor_blocks_before_requirements(reset_db_pool: str) -> None:
    """Also fail every requirement so the co-location error proves it short-circuits their read."""
    pool = await db.get_pool()
    pid = "cap_gate_absent"
    await seed_warrior_owning_base(
        pool, pid, _BASE, location_id=_AT_MENTOR
    )  # no gate seeding -> requirements also unmet
    await _load_catalogs()

    ctx = make_context(player_id=pid, location_id=_AWAY)
    with pytest.raises(ToolError, match="isn't here"):
        await mentor_variant_tools._learn_variant_impl(ctx, _WIDE)
    assert await _training_activities(pool, pid) == []  # no training initiated


@pytest.mark.asyncio
async def test_requirements_unmet_blocks(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    pid = "cap_gate_unmet"
    await seed_warrior_owning_base(
        pool, pid, _BASE, location_id=_AT_MENTOR
    )  # co-located below, but no requirement seeding
    await _load_catalogs()

    ctx = make_context(player_id=pid, location_id=_AT_MENTOR)
    with pytest.raises(ToolError, match="You can't train") as exc:
        await mentor_variant_tools._learn_variant_impl(ctx, _WIDE)
    message = str(exc.value)
    assert "disposition" in message and "gold" in message and "skill" in message
    assert await _training_activities(pool, pid) == []


async def test_faded_standing_blocks_training(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    pid = "cap_gate_faded"
    await seed_warrior_owning_base(pool, pid, _BASE, location_id=_AT_MENTOR)
    anchor = aethos_clock.now() - 14 * aethos_clock.world_clock().real_day
    await seed_mentor_training_gates(pool, pid, _MENTOR, standing_at=anchor)
    await _load_catalogs()

    ctx = make_context(player_id=pid, location_id=_AT_MENTOR)
    with pytest.raises(ToolError, match="disposition: need friendly, have neutral"):
        await mentor_variant_tools._learn_variant_impl(ctx, _WIDE)
    assert await _training_activities(pool, pid) == []
