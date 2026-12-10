"""Persist target and caster separately, differing only in the target flag, so caster-keyed revival refusal cannot pass."""

from __future__ import annotations

import json

import pytest
from acceptance.seeds import seed_known_spells
from livekit.agents.llm import ToolError
from sample_fixtures import make_context, make_mock_room

import db
import db_mutations_resurrection as dmr
import db_queries
from spell_casting import _cast_spell_impl

pytestmark = pytest.mark.shipped_pack_pending

_REVIVAL = "divine_revivify"  # real catalog spell, focus_cost 5
_REVIVAL_FOCUS_COST = 5
_NON_REVIVAL = "arcane_bolt"  # real catalog cantrip, focus_cost 0, not in REVIVAL_SPELL_IDS


async def _seed_player(pool, player_id: str, *, known_spells: tuple[str, ...] = (), **overrides) -> None:
    """Upsert a living players.data row with a full Focus pool (so an allowed cast can spend it)."""
    data = {
        "player_id": player_id,
        "class": "cleric",
        "level": 5,
        "focus": {"current": 10, "max": 10},
    }
    data.update(overrides)
    await pool.execute(
        "INSERT INTO players (player_id, data) VALUES ($1, $2::jsonb) "
        "ON CONFLICT (player_id) DO UPDATE SET data = $2::jsonb",
        player_id,
        json.dumps(data),
    )
    await seed_known_spells(pool, player_id, known_spells)


# --- Scenario A: revival on a Hollow-killed target is refused, keyed on the TARGET (AC1) ---


async def test_revival_on_hollow_killed_target_refused_caster_untouched(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    caster_id, corpse_id = "cap_m11_a_caster", "cap_m11_a_corpse"
    await _seed_player(pool, caster_id, known_spells=(_REVIVAL,))  # living caster, full Focus
    await _seed_player(pool, corpse_id)
    await dmr.set_hollow_killed(corpse_id, conn=pool)  # persist the corpse's flag (story-007 producer)
    assert await dmr.read_hollow_killed(corpse_id, conn=pool) is True
    assert await dmr.read_hollow_killed(caster_id, conn=pool) is False  # caster is NOT Hollow-killed

    ctx = make_context(player_id=caster_id, room=make_mock_room())
    # Target-keyed: the living caster would NOT be refused under the reverted caster-keyed wire.
    with pytest.raises(ToolError, match="Hollow-killed"):
        await _cast_spell_impl(ctx, _REVIVAL, target_id=corpse_id)

    # The gate fired before any Focus/Resonance write — the caster's Focus is untouched.
    reloaded = await db_queries.get_player(caster_id, conn=pool)
    assert reloaded is not None
    assert reloaded["focus"]["current"] == 10


# --- Scenario B: the SAME revival on a LIVING target resolves + spends Focus (AC2) ---


async def test_revival_on_living_target_resolves_and_spends_focus(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    caster_id, ally_id = "cap_m11_b_caster", "cap_m11_b_ally"
    await _seed_player(pool, caster_id, known_spells=(_REVIVAL,))
    await _seed_player(pool, ally_id)  # living ally, not Hollow-killed
    ctx = make_context(player_id=caster_id, room=make_mock_room())

    raw = await _cast_spell_impl(ctx, _REVIVAL, target_id=ally_id)
    packet = json.loads(raw)
    assert packet["target_id"] == ally_id  # the cast addressed the ally

    # The real cast executed (not just the gate): Focus dropped by the spell's cost.
    reloaded = await db_queries.get_player(caster_id, conn=pool)
    assert reloaded is not None
    assert reloaded["focus"]["current"] == 10 - _REVIVAL_FOCUS_COST


# --- Scenario C: a non-revival targeted cast resolves + carries target_id (AC2, durable) ---


async def test_non_revival_targeted_cast_resolves_with_target_id(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    caster_id = "cap_m11_c_caster"
    await _seed_player(pool, caster_id, known_spells=(_NON_REVIVAL,))
    ctx = make_context(player_id=caster_id, room=make_mock_room())

    # A non-revival spell skips the revival gate entirely — the target need not be a player row
    # (an object/area id is carried straight into the packet for the DM to voice).
    raw = await _cast_spell_impl(ctx, _NON_REVIVAL, target_id="altar_object")
    packet = json.loads(raw)
    assert packet["target_id"] == "altar_object"
