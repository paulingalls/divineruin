# proof-family: progression
"""Advance training directly to avoid worker LLM/TTS machinery. Distinct base/variant costs prove selection and replacement."""

from __future__ import annotations

import json
from collections.abc import Iterator

import httpx
import pytest
from acceptance._server import start_server
from acceptance.seeds import seed_mentor_training_gates, seed_warrior_owning_base
from sample_fixtures import make_context

import abilities
import ability_persistence
import ability_variants
import activate_tools
import db
import db_queries
import mentor_variant_progress
import mentor_variant_tools

_BASE = "warrior_cleaving_blow"
_WIDE = "fixture_wide_swing"  # cost {stamina: 5}
_CLOSE = "fixture_close_swing"  # cost {stamina: 3, focus: 1}
_CYCLES_REQUIRED = 3  # technique_mentor_variant


@pytest.fixture(scope="module")
def capstone_server(migrated_db: str) -> Iterator[dict[str, str]]:
    """Bun REST server bound to the migrated testcontainer, for the module."""
    yield from start_server(migrated_db)


async def _load_catalogs() -> None:
    """Load the ability + mentor-variant catalogs from the seeded testcontainer."""
    await abilities.load_abilities()
    await ability_variants.load_ability_variants()
    assert abilities.is_loaded() and ability_variants.is_loaded()


# --- message_event surface (Python train -> unlock -> activate path) ---


@pytest.mark.asyncio
async def test_variant_train_unlock_activate_by_variant_id(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    pid = "cap_m9_train"
    await seed_warrior_owning_base(pool, pid, _BASE, location_id="fixture_training_yard")
    await seed_mentor_training_gates(pool, pid, "fixture_mentor")
    await _load_catalogs()

    # learn(variant) initiates the mentor training loop (story-002) on real rows. The ctx is
    # located at the fixture mentor's schedule stage so the M6.3 co-location gate passes.
    ctx = make_context(player_id=pid, location_id="fixture_training_yard")
    started = json.loads(await mentor_variant_tools._learn_variant_impl(ctx, _WIDE))
    assert started["training_started"] == _WIDE
    assert started["ability_id"] == _BASE
    assert started["cycles_required"] == _CYCLES_REQUIRED

    progress = await mentor_variant_progress.get_learning_progress(pid, _WIDE, conn=pool)
    assert progress is not None and progress["cycles_completed"] == 0
    assert await mentor_variant_progress.is_unlocked(pid, _WIDE, conn=pool) is False

    # Drive the loop directly (no worker => no TTS/LLM). Unlocks only on the final cycle.
    for cycle in (1, 2):
        result = await mentor_variant_progress.advance_learning_cycle(pid, _WIDE, _CYCLES_REQUIRED, conn=pool)
        assert result["completed"] is False, f"cycle {cycle} must not complete"
        assert await mentor_variant_progress.is_unlocked(pid, _WIDE, conn=pool) is False
    final = await mentor_variant_progress.advance_learning_cycle(pid, _WIDE, _CYCLES_REQUIRED, conn=pool)
    assert final["completed"] is True

    # Worker promotion steps (record_unlocked + set_active_variant), without the worker.
    await mentor_variant_progress.record_unlocked(pid, _WIDE, conn=pool)
    await ability_persistence.set_active_variant(pid, _BASE, _WIDE, conn=pool)
    assert await mentor_variant_progress.is_unlocked(pid, _WIDE, conn=pool) is True
    assert await ability_persistence.get_active_variant(pid, _BASE, conn=pool) == _WIDE

    raw = await activate_tools._activate_impl(make_context(player_id=pid, location_id="fixture_training_yard"), _WIDE)
    result = json.loads(raw)
    variant = ability_variants.get_variant(_BASE, _WIDE)
    assert result["deducted"] == {"stamina": 5, "focus": 0}
    assert result["narration_cue"] == variant.narration_cue
    assert result["cultural_attribution"] == "Spindle quay practice"
    assert result["effect"] == variant.effect

    # Real DB mutation: stamina decremented by the VARIANT cost, 10 -> 5.
    player = await db_queries.get_player(pid)
    assert player is not None and player["stamina"]["current"] == 5


@pytest.mark.asyncio
async def test_base_activation_unchanged_with_active_focus_variant(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    pid = "cap_m9_base"
    await seed_warrior_owning_base(pool, pid, _BASE, location_id="fixture_training_yard")
    await _load_catalogs()
    await mentor_variant_progress.record_unlocked(pid, _CLOSE, conn=pool)
    await ability_persistence.set_active_variant(pid, _BASE, _CLOSE, conn=pool)
    await pool.execute(
        "UPDATE players SET data = jsonb_set(data, '{focus,current}', '0') WHERE player_id = $1",
        pid,
    )

    raw = await activate_tools._activate_impl(make_context(player_id=pid, location_id="fixture_training_yard"), _BASE)
    result = json.loads(raw)
    base = abilities.get_ability(_BASE)
    assert result["deducted"] == {"stamina": 4, "focus": 0}
    assert result["narration_cue"] == base.narration_cue
    assert result["effect"] == base.effect
    assert "cultural_attribution" not in result

    player = await db_queries.get_player(pid)
    assert player is not None
    assert player["stamina"]["current"] == 6 and player["focus"]["current"] == 0


@pytest.mark.asyncio
async def test_active_variant_replaced_on_real_db(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    pid = "cap_m9_replace"
    await seed_warrior_owning_base(pool, pid, _BASE, location_id="fixture_training_yard")
    await _load_catalogs()

    await mentor_variant_progress.record_unlocked(pid, _WIDE, conn=pool)
    await ability_persistence.set_active_variant(pid, _BASE, _WIDE, conn=pool)
    first = json.loads(
        await activate_tools._activate_impl(make_context(player_id=pid, location_id="fixture_training_yard"), _WIDE)
    )
    assert first["deducted"] == {"stamina": 5, "focus": 0}

    # Unlock + activate a second variant for the SAME technique — it replaces, not duplicates.
    await mentor_variant_progress.record_unlocked(pid, _CLOSE, conn=pool)
    await ability_persistence.set_active_variant(pid, _BASE, _CLOSE, conn=pool)
    rows = await pool.fetch(
        "SELECT variant_id FROM character_active_variants WHERE player_id = $1 AND ability_id = $2",
        pid,
        _BASE,
    )
    assert len(rows) == 1, "one active variant per technique (PK player_id, ability_id)"
    assert rows[0]["variant_id"] == _CLOSE

    # Reset pools, then activation now deducts the Far Quay cost (stamina 3 + focus 1).
    await pool.execute(
        "UPDATE players SET data = jsonb_set(jsonb_set(data, '{stamina,current}', '10'), '{focus,current}', '10') "
        "WHERE player_id = $1",
        pid,
    )
    second = json.loads(
        await activate_tools._activate_impl(make_context(player_id=pid, location_id="fixture_training_yard"), _CLOSE)
    )
    assert second["deducted"] == {"stamina": 3, "focus": 1}
    assert second["cultural_attribution"] == "Far Quay drill"
    player = await db_queries.get_player(pid)
    assert player is not None
    assert player["stamina"]["current"] == 7 and player["focus"]["current"] == 9


# --- http_websocket surface (TS server mentor-variant load path) ---


def test_server_boots_with_mentor_variants_loaded_from_real_db(capstone_server: dict[str, str]) -> None:
    # The fixture only yields after the Bun server reaches ready; its startup Promise.all runs
    # loadMentorVariants() (story-001) against the seeded testcontainer, so a served response proves
    # every variant parsed without failing boot — a malformed/missing row would crash
    # parseMentorVariantRow first (the cross-language parity letter for the M9 catalog).
    response = httpx.get(capstone_server["base_url"], timeout=5.0)
    assert response.status_code < 500
