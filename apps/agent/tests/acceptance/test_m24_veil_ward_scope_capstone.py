"""Use unique scope ids: a ward left at a shared location would silently halve other tests' casts."""

from __future__ import annotations

import json

import pytest
from acceptance._capstone_helpers import _resolve_round
from acceptance.seeds import location_row, seed_player_with_pools
from combat._helpers import _damage_resolver
from livekit.agents.llm import ToolError
from sample_fixtures import make_context, make_mock_room, published_payloads

import combat_init
import combat_turn
import db
import db_mutations
import db_mutations_resonance
import event_types as E
import spell_casting
import spells
import veil_anchor_tools
import veil_ward_tools

pytestmark = pytest.mark.shipped_pack_pending

_WEAPON = {"name": "Longsword", "damage": "1d8", "damage_type": "slashing", "properties": []}
_SPELL_ID = "arcane_fireball"
_HALLS = (
    "cap_m24_ac1_hall",
    "cap_m24_ac2_hall",
    "cap_m24_ac3_hall",
    "cap_m24_ac4_paladin_hall",
    "cap_m24_ac4_anchor_hall",
)


def _hall(location_id: str) -> dict:
    """A schema-valid off-catalog hall; each hall takes its own map position."""
    return location_row(
        location_id,
        x=991,
        y=_HALLS.index(location_id),
        name="Hall",
        terrain="city",
        region_type="city",
        district="hall",
        atmosphere="Quiet hall.",
    )


def _ward_events(room) -> list[dict]:
    """Every VEIL_WARD_CHANGED the DM broadcast, in order. One room-wide publish per change --
    there are no per-participant sends, so a single active=True packet is what lights both clients."""
    return [p for p in published_payloads(room) if p["type"] == E.VEIL_WARD_CHANGED]


async def _bump_level(pool, player_id: str, level: int) -> None:
    """Raise the seeded character to its ward threshold."""
    await pool.execute(
        "UPDATE players SET data = jsonb_set(data, '{level}', $2::jsonb) WHERE player_id = $1",
        player_id,
        json.dumps(level),
    )


async def _equip_weapon(pool, player_id: str) -> None:
    """So combat_init synthesizes a non-empty action_pool (it builds the pool from equipment
    entries that carry `damage`) -- needed for an ATTACK declaration to land real damage."""
    await pool.execute(
        "UPDATE players SET data = jsonb_set(data, '{equipment}', $2::jsonb) WHERE player_id = $1",
        player_id,
        json.dumps({"main_hand": _WEAPON}),
    )


async def _outlast_fireballs(ctx, pool):
    """Fireball lands real damage (3d6 a cast); give the wisp HP to outlast every cast the test makes."""
    state = ctx.userdata.combat_state
    enemy = next(p for p in state.participants if p.type == "enemy")
    enemy.hp_max = enemy.hp_current = 500
    await db_mutations.save_combat_state(state.combat_id, state.to_dict(), conn=pool)
    return enemy


async def test_ward_raised_by_one_member_halves_every_caster_in_the_encounter(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    a, b = "cap_m24_ac1_cleric", "cap_m24_ac1_mage"
    location = "cap_m24_ac1_hall"
    await pool.execute(
        "INSERT INTO locations (id, data) VALUES ($1, $2::jsonb) ON CONFLICT (id) DO NOTHING",
        location,
        json.dumps(_hall(location)),
    )
    await seed_player_with_pools(pool, player_id=a, class_="cleric", focus_current=20, known_spells=(_SPELL_ID,))
    await _bump_level(pool, a, 7)
    await seed_player_with_pools(pool, player_id=b, class_="mage", focus_current=20, known_spells=(_SPELL_ID,))
    await spells.load_spells()

    spell = spells.get_spell(_SPELL_ID)
    base = spell.resonance_by_source[spell.source]  # 3
    assert base > 1  # halving is observable (3 -> 1, not 0 -> 0)

    room = make_mock_room()
    ctx = make_context(a, location_id=location, room=room, party_member_ids=[b])
    # Different standing totals expose a cast that overwrites the other caster.
    await spell_casting._cast_spell_impl(ctx, _SPELL_ID)
    raw = await combat_init._start_combat_impl(ctx, "hollow_wisp", "A hollow wisp coalesces from the drift.")
    assert isinstance(raw, tuple)  # hostile encounter -> combat handoff
    cs = ctx.userdata.combat_state
    enemy = await _outlast_fireballs(ctx, pool)

    def _cast_decls() -> dict:
        return {
            a: {"type": "ability", "action": _SPELL_ID, "target_id": enemy.id},
            b: {"type": "ability", "action": _SPELL_ID, "target_id": enemy.id},
            enemy.id: {"type": "attack", "action": enemy.action_pool[0]["name"], "target_id": a},
        }

    # Phase 1, unwarded: both cast at the unhalved baseline.
    await combat_turn._declare_phase_impl(ctx, _cast_decls())
    result1 = await _resolve_round(ctx, resolver=_damage_resolver(3))
    assert not isinstance(result1, tuple)  # combat continues
    packets1 = {p["actor_id"]: p for p in result1["packets"]}
    assert packets1[a]["cast"]["ward_active"] is False
    assert packets1[a]["cast"]["resonance_generated"] == base
    assert packets1[b]["cast"]["ward_active"] is False
    assert packets1[b]["cast"]["resonance_generated"] == base

    # A raises a Cleric ward (the real activation tool, real pool).
    await veil_ward_tools._activate_veil_ward_impl(ctx, True)

    # Phase 2, warded: BOTH the raiser and the non-raiser halve.
    await combat_turn._declare_phase_impl(ctx, _cast_decls())
    result2 = await _resolve_round(ctx, resolver=_damage_resolver(3))
    assert not isinstance(result2, tuple)
    packets2 = {p["actor_id"]: p for p in result2["packets"]}
    assert packets2[a]["cast"]["ward_active"] is True
    assert packets2[a]["cast"]["resonance_generated"] == base // 2
    assert packets2[b]["cast"]["ward_active"] is True
    assert packets2[b]["cast"]["resonance_generated"] == base // 2

    combat_generation_after_decay = base + base // 2 - 2
    for player_id, expected in ((a, base + combat_generation_after_decay), (b, combat_generation_after_decay)):
        persisted = await db_mutations_resonance.read_player_resonance(player_id, conn=pool)
        assert ctx.userdata.member_state(player_id).resonance.current == persisted["current"] == expected

    # Both clients light up: ONE scope-wide broadcast, no caster_id to filter on.
    ward_events = _ward_events(room)
    assert len(ward_events) == 1
    payload = ward_events[0]
    assert payload["active"] is True
    assert payload["scope_kind"] == "encounter"
    assert payload["scope_id"] == cs.combat_id
    assert payload["source"] == "cleric"
    assert "caster_id" not in payload


async def test_encounter_ward_dies_with_the_combat_and_the_next_cast_is_unhalved(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    player_id = "cap_m24_ac2_cleric"
    location = "cap_m24_ac2_hall"
    await pool.execute(
        "INSERT INTO locations (id, data) VALUES ($1, $2::jsonb) ON CONFLICT (id) DO NOTHING",
        location,
        json.dumps(_hall(location)),
    )
    await seed_player_with_pools(
        pool, player_id=player_id, class_="cleric", focus_current=20, known_spells=(_SPELL_ID,)
    )
    await _bump_level(pool, player_id, 7)
    await _equip_weapon(pool, player_id)
    await spells.load_spells()

    spell = spells.get_spell(_SPELL_ID)
    base = spell.resonance_by_source[spell.source]

    room = make_mock_room()
    ctx = make_context(player_id, location_id=location, room=room)
    raw = await combat_init._start_combat_impl(ctx, "hollow_wisp", "A hollow wisp coalesces from the drift.")
    assert isinstance(raw, tuple)
    combat_id = ctx.userdata.combat_state.combat_id
    enemy = next(p for p in ctx.userdata.combat_state.participants if p.type == "enemy")

    await veil_ward_tools._activate_veil_ward_impl(ctx, True)
    assert ctx.userdata.combat_state.veil_ward == {"source": "cleric", "rounds_remaining": None}

    # Drop the wisp (22 HP) in one hit -> combat ends this phase.
    decls = {
        player_id: {"type": "attack", "action": "Longsword", "target_id": enemy.id},
        enemy.id: {"type": "attack", "action": enemy.action_pool[0]["name"], "target_id": player_id},
    }
    await combat_turn._declare_phase_impl(ctx, decls)
    result = await _resolve_round(ctx, resolver=_damage_resolver(22))
    assert isinstance(result, tuple)  # the winning wrap fires end_combat and hands back
    assert ctx.userdata.combat_state is None

    # The combat row is gone, and the encounter ward NEVER had a veil_wards row -- for either scope.
    assert await pool.fetchrow("SELECT 1 FROM combat_instances WHERE combat_id = $1", combat_id) is None
    assert await pool.fetchval("SELECT count(*) FROM veil_wards WHERE scope_id = $1", combat_id) == 0
    assert await pool.fetchval("SELECT count(*) FROM veil_wards WHERE scope_id = $1", location) == 0

    # combat-end broadcast the ward's expiry: no location ward covers this scope, so active=False.
    assert _ward_events(room)[-1]["active"] is False

    # A following out-of-combat cast generates the unhalved baseline.
    packet = json.loads(await spell_casting._cast_spell_impl(ctx, _SPELL_ID))
    assert packet["ward_active"] is False
    assert packet["resonance_generated"] == base


async def test_no_player_row_carries_legacy_ward_state(reset_db_pool: str) -> None:
    """Raise a real combat ward before checking the legacy key; untouched seed rows cannot reach a producer reintroducing it."""
    pool = await db.get_pool()
    player_id = "cap_m24_ac3_cleric"
    location = "cap_m24_ac3_hall"
    await pool.execute(
        "INSERT INTO locations (id, data) VALUES ($1, $2::jsonb) ON CONFLICT (id) DO NOTHING",
        location,
        json.dumps(_hall(location)),
    )
    await seed_player_with_pools(pool, player_id=player_id, class_="cleric", focus_current=20)
    await _bump_level(pool, player_id, 7)

    ctx = make_context(player_id, location_id=location)
    raw = await combat_init._start_combat_impl(ctx, "hollow_wisp", "A hollow wisp coalesces from the drift.")
    assert isinstance(raw, tuple)
    await veil_ward_tools._activate_veil_ward_impl(ctx, True)
    # The ward is up, and it lives on the encounter scope -- its one home.
    assert ctx.userdata.combat_state.veil_ward == {"source": "cleric", "rounds_remaining": None}

    # The raiser's own row carries no ward state -- the scope owns the ward, not the player...
    assert await pool.fetchval("SELECT data ? 'veil_ward' FROM players WHERE player_id = $1", player_id) is False
    # ...and no row anywhere does.
    assert await pool.fetchval("SELECT count(*) FROM players WHERE data ? 'veil_ward'") == 0
    # Nor did the raise leak a location row for a scope it never targeted.
    assert await pool.fetchval("SELECT count(*) FROM veil_wards WHERE scope_id = $1", location) == 0


async def test_paladin_rounds_ward_expires_on_the_third_wrap(reset_db_pool: str) -> None:
    """Check the HUD as well as the expired mechanic, otherwise a stale lit indicator can lie about halving."""
    pool = await db.get_pool()
    player_id = "cap_m24_ac4_paladin"
    location = "cap_m24_ac4_paladin_hall"
    await pool.execute(
        "INSERT INTO locations (id, data) VALUES ($1, $2::jsonb) ON CONFLICT (id) DO NOTHING",
        location,
        json.dumps(_hall(location)),
    )
    await seed_player_with_pools(
        pool, player_id=player_id, class_="paladin", focus_current=30, known_spells=(_SPELL_ID,)
    )
    await _bump_level(pool, player_id, 9)
    await spells.load_spells()
    spell = spells.get_spell(_SPELL_ID)
    base = spell.resonance_by_source[spell.source]

    room = make_mock_room()
    ctx = make_context(player_id, location_id=location, room=room)
    raw = await combat_init._start_combat_impl(ctx, "hollow_wisp", "A hollow wisp coalesces from the drift.")
    assert isinstance(raw, tuple)
    combat_id = ctx.userdata.combat_state.combat_id
    enemy = await _outlast_fireballs(ctx, pool)

    with pytest.raises(ToolError, match="requires level 10"):
        await veil_ward_tools._activate_veil_ward_impl(ctx, True)
    await _bump_level(pool, player_id, 10)
    receipt = json.loads(await veil_ward_tools._activate_veil_ward_impl(ctx, True))
    assert receipt["deducted"] == {"focus": 3, "stamina": 3}
    player = json.loads(await pool.fetchval("SELECT data FROM players WHERE player_id = $1", player_id))
    assert (player["focus"]["current"], player["stamina"]["current"]) == (27, 7)
    assert ctx.userdata.combat_state.veil_ward == {"source": "paladin", "rounds_remaining": 3}
    assert _ward_events(room)[-1]["active"] is True  # the raise lit the HUD

    for warded, expected_remaining in ((True, 2), (True, 1), (True, None), (False, None)):
        decls = {
            player_id: {"type": "ability", "action": _SPELL_ID, "target_id": enemy.id},
            enemy.id: {"type": "attack", "action": enemy.action_pool[0]["name"], "target_id": player_id},
        }
        await combat_turn._declare_phase_impl(ctx, decls)
        result = await _resolve_round(ctx, resolver=_damage_resolver(1))
        assert not isinstance(result, tuple)
        cast = next(p["cast"] for p in result["packets"] if p["actor_id"] == player_id)
        assert cast["ward_active"] is warded
        assert cast["resonance_generated"] == (base // 2 if warded else base)
        ward = ctx.userdata.combat_state.veil_ward
        if expected_remaining is None:
            assert ward is None
        else:
            assert ward == {"source": "paladin", "rounds_remaining": expected_remaining}
        assert _ward_events(room)[-1]["active"] is (expected_remaining is not None)

    # The expiring wrap darkened the HUD: no scope covers the party, so active=False.
    expiry = _ward_events(room)[-1]
    assert expiry["active"] is False
    assert expiry["scope_kind"] is None and expiry["scope_id"] is None

    # The ROUNDS clock never touched veil_wards -- for either scope.
    assert await pool.fetchval("SELECT count(*) FROM veil_wards WHERE scope_id = $1", combat_id) == 0
    assert await pool.fetchval("SELECT count(*) FROM veil_wards WHERE scope_id = $1", location) == 0


async def test_anchor_survives_wrap_beats_and_expires_on_the_world_clock(reset_db_pool: str) -> None:
    """Expiration is lazy on read; the row may remain after its world-clock deadline."""
    pool = await db.get_pool()
    player_id = "cap_m24_ac4_anchor"
    location = "cap_m24_ac4_anchor_hall"
    await pool.execute(
        "INSERT INTO locations (id, data) VALUES ($1, $2::jsonb) ON CONFLICT (id) DO NOTHING",
        location,
        json.dumps(_hall(location)),
    )
    await seed_player_with_pools(pool, player_id=player_id, class_="mage", focus_current=20, known_spells=(_SPELL_ID,))
    await _equip_weapon(pool, player_id)
    await db_mutations.add_inventory_item(player_id, "veil_ward_anchor_small", 1, tainted=False, conn=pool)
    await spells.load_spells()

    spell = spells.get_spell(_SPELL_ID)
    base = spell.resonance_by_source[spell.source]

    ctx = make_context(player_id, location_id=location)
    await veil_anchor_tools._deploy_veil_anchor_impl(ctx, "veil_ward_anchor_small")
    assert ctx.userdata.location_ward is not None

    raw = await combat_init._start_combat_impl(ctx, "hollow_wisp", "A hollow wisp coalesces from the drift.")
    assert isinstance(raw, tuple)
    assert ctx.userdata.combat_state.veil_ward is None  # no encounter ward raised
    combat_id = ctx.userdata.combat_state.combat_id
    enemy = await _outlast_fireballs(ctx, pool)

    for _ in range(3):
        decls = {
            player_id: {"type": "ability", "action": _SPELL_ID, "target_id": enemy.id},
            enemy.id: {"type": "attack", "action": enemy.action_pool[0]["name"], "target_id": player_id},
        }
        await combat_turn._declare_phase_impl(ctx, decls)
        result = await _resolve_round(ctx, resolver=_damage_resolver(1))
        assert not isinstance(result, tuple)
        packets = {p["actor_id"]: p for p in result["packets"]}
        assert packets[player_id]["cast"]["ward_active"] is True
        assert packets[player_id]["cast"]["resonance_generated"] == base // 2
        # The WRAP beat never touches the world-clock scope: no encounter ward appears.
        assert ctx.userdata.combat_state.veil_ward is None

    # The location ward never leaked into the encounter scope.
    assert await pool.fetchval("SELECT count(*) FROM veil_wards WHERE scope_id = $1", combat_id) == 0

    # Advance the world clock past the anchor's expiry.
    await pool.execute("UPDATE veil_wards SET expires_at = NOW() - interval '1 second' WHERE scope_id = $1", location)
    # Lazy expiry: the row is still present -- nothing sweeps veil_wards, only the read hides it.
    assert await pool.fetchval("SELECT count(*) FROM veil_wards WHERE scope_id = $1", location) == 1

    # End the fight with a lethal ATTACK so the next cast is genuinely out-of-combat.
    decls = {
        player_id: {"type": "attack", "action": "Longsword", "target_id": enemy.id},
        enemy.id: {"type": "attack", "action": enemy.action_pool[0]["name"], "target_id": player_id},
    }
    await combat_turn._declare_phase_impl(ctx, decls)
    result = await _resolve_round(ctx, resolver=_damage_resolver(500))
    assert isinstance(result, tuple)
    assert ctx.userdata.combat_state is None

    packet = json.loads(await spell_casting._cast_spell_impl(ctx, _SPELL_ID))
    assert packet["ward_active"] is False
    assert packet["resonance_generated"] == base
