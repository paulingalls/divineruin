# proof-family: multiplayer
"""Use distinct ids per scenario because reset_db_pool is function-scoped while its seeded database is session-scoped."""

from __future__ import annotations

import json

import pytest
from acceptance._capstone_helpers import _resolve_round
from acceptance.seeds import seed_player
from combat._helpers import _damage_resolver
from sample_fixtures import make_context, make_mock_room, published_payloads

import combat_end
import combat_init
import combat_turn
import condition_produce
import db
import db_mutations
import db_mutations_conditions
import db_mutations_resonance
import db_queries
import event_types as E
from combat_events import EventSink
from session_data import CombatParticipant, CombatState

_WEAPON = {"id": "longsword_guild", "name": "Longsword", "damage": "1d8", "damage_type": "slashing", "properties": []}


async def _seed_armed(pool, player_id: str, *, location_id: str = "fixture_quay") -> None:
    """Seed a default player (seeds.py: level 2, hp 28/28, ac 15) armed with a Longsword so
    combat_init derives a non-empty action_pool from equipment."""
    await seed_player(pool, player_id=player_id, location_id=location_id)
    await pool.execute(
        "UPDATE players SET data = jsonb_set(data, '{equipment}', $2::jsonb) WHERE player_id = $1",
        player_id,
        json.dumps({"main_hand": _WEAPON}),
    )


# --- AC1: two PCs enter one combat ---


async def test_two_pc_combat_init_builds_both_player_participants(reset_db_pool):
    pool = await db.get_pool()
    pc1, pc2 = "cap_m14_init_pc1", "cap_m14_init_pc2"
    await _seed_armed(pool, pc1)
    await _seed_armed(pool, pc2)

    ctx = make_context(pc1, location_id="fixture_quay", room=make_mock_room(), party_member_ids=[pc2])
    assert ctx.userdata.party.member_ids == [pc1, pc2]  # 2-member party is the participation SSOT

    raw = await combat_init._start_combat_impl(ctx, "hollow_wisp", "A hollow wisp coalesces from the drift.")
    assert isinstance(raw, tuple)  # hostile encounter -> combat handoff

    cs = ctx.userdata.combat_state
    assert cs is not None
    players = [p for p in cs.participants if p.type == "player"]
    assert {p.id for p in players} == {pc1, pc2}  # one player participant per party member
    assert all(p.action_pool for p in players)  # each PC armed from its own equipment


# --- AC2: phase loop + per-member Resonance decay ---


async def test_two_pc_phase_loop_decays_each_resonance_independently(reset_db_pool):
    pool = await db.get_pool()
    pc1, pc2 = "cap_m14_res_pc1", "cap_m14_res_pc2"
    await _seed_armed(pool, pc1)
    await _seed_armed(pool, pc2)

    ctx = make_context(pc1, location_id="fixture_quay", room=make_mock_room(), party_member_ids=[pc2])
    raw = await combat_init._start_combat_impl(ctx, "hollow_wisp", "A hollow wisp coalesces from the drift.")
    assert isinstance(raw, tuple)
    cs = ctx.userdata.combat_state
    enemy = next(p for p in cs.participants if p.type == "enemy")

    # Seed DISTINCT resonance per member (in-memory base the decay reads + persisted DB baseline).
    bases = {pc1: 9, pc2: 6}
    for m in ctx.userdata.party.members:
        m.resonance.current = bases[m.player_id]
        await db_mutations_resonance.update_player_resonance(m.player_id, bases[m.player_id], conn=pool)

    # Drive one phase. Small fixed damage so nobody dies (wisp 22 HP, PCs 28 HP) -> combat continues
    # and the phase WRAP fires the per-member Resonance decay.
    decls = {
        pc1: {"type": "attack", "action": "Longsword", "target_id": enemy.id},
        pc2: {"type": "attack", "action": "Longsword", "target_id": enemy.id},
        enemy.id: {"type": "attack", "action": enemy.action_pool[0]["name"], "target_id": pc1},
    }
    await combat_turn._declare_phase_impl(ctx, decls)
    result = await _resolve_round(ctx, resolver=_damage_resolver(3))
    assert not isinstance(result, tuple)  # combat continues (no wipe/victory this phase)

    post = {m.player_id: m.resonance.current for m in ctx.userdata.party.members}
    assert post[pc1] < bases[pc1] and post[pc2] < bases[pc2]  # each decayed from its own base
    assert post[pc1] != post[pc2]  # independent pools — distinct bases stay distinct
    expected_packets = []
    for pid in (pc1, pc2):
        persisted = await db_mutations_resonance.read_player_resonance(pid, conn=pool)
        assert persisted["current"] == post[pid]
        expected_packets.append({"type": E.RESONANCE_CHANGED, "caster_id": pid, "state": persisted["state"]})
    assert [
        packet for packet in published_payloads(ctx.userdata.room) if packet["type"] == E.RESONANCE_CHANGED
    ] == expected_packets


# --- AC3: party wipe -> per-anchor resurrection ---


def _fallen_player(player_id: str) -> CombatParticipant:
    return CombatParticipant(
        id=player_id, name=player_id, type="player", initiative=12, hp_current=0, hp_max=28, ac=15, is_fallen=True
    )


async def _seed_for_wipe(pool, player_id: str, last_rested: str) -> None:
    """Seed a player whose death site is off-catalog (tiers 1-2 fall through) with a DISTINCT
    in-catalog last_rested settlement, so each member resurrects at its OWN tier-3 anchor."""
    await seed_player(pool, player_id=player_id, location_id="off_catalog_wilds")
    await pool.execute(
        "UPDATE players SET data = jsonb_set(data, '{last_rested_settlement_id}', $2::jsonb) WHERE player_id = $1",
        player_id,
        json.dumps(last_rested),
    )


async def test_party_wipe_resurrects_each_member_at_own_anchor(reset_db_pool):
    pool = await db.get_pool()
    pc1, pc2 = "cap_m14_wipe_pc1", "cap_m14_wipe_pc2"
    await _seed_for_wipe(pool, pc1, "fixture_outer_quay")
    await _seed_for_wipe(pool, pc2, "fixture_quay")

    ctx = make_context(pc1, location_id="off_catalog_wilds", room=make_mock_room(), party_member_ids=[pc2])
    enemy = CombatParticipant(
        id="cap_m14_wipe_wisp", name="Wisp", type="enemy", initiative=10, hp_current=0, hp_max=22, ac=14, is_fallen=True
    )
    cs = CombatState(
        combat_id="cap_m14_wipe_combat",
        participants=[_fallen_player(pc1), _fallen_player(pc2), enemy],
        initiative_order=[pc1, pc2, "cap_m14_wipe_wisp"],
    )
    ctx.userdata.combat_state = cs

    async with db.transaction() as conn:
        await combat_end._end_combat_db(
            ctx.userdata, cs, "defeat", mutations=db_mutations, queries=db_queries, conn=conn, sink=EventSink()
        )

    # Both members revived at their OWN anchors, each with an independent death recorded.
    row1 = await db_queries.get_player(pc1, conn=pool)
    row2 = await db_queries.get_player(pc2, conn=pool)
    assert row1 is not None and row2 is not None
    assert row1["location_id"] == "fixture_outer_quay"  # PC1's own tier-3 anchor
    assert row2["location_id"] == "fixture_quay"  # PC2's own tier-3 anchor (divergent)
    assert row1["death_history"]["count"] == 1
    assert row2["death_history"]["count"] == 1


# --- AC4: OOC cross-player buff + party gate ---


async def test_ooc_buff_lands_on_ally_and_gate_rejects_non_party_target(reset_db_pool):
    pool = await db.get_pool()
    caster, ally, stranger = "cap_m14_buff_caster", "cap_m14_buff_ally", "cap_m14_buff_stranger"
    await seed_player(pool, player_id=caster, location_id="fixture_quay")
    await seed_player(pool, player_id=ally, location_id="fixture_quay")
    caster_row = await db_queries.get_player(caster, conn=pool)
    assert caster_row is not None

    # Buff a party ally -> Blessed lands on the ally's players.data conditions SSOT.
    voiced = await condition_produce.produce_ooc_condition(
        "blessed",
        "divine_bless",
        target_id=ally,
        target_ids=None,
        caster_row=caster_row,
        caster_id=caster,
        party_member_ids=[caster, ally],
        companion_id=None,
        conn=pool,
    )
    assert ally in voiced
    ally_conditions = await db_mutations_conditions.read_player_conditions(ally, conn=pool)
    assert "blessed" in [c["type"] for c in ally_conditions]

    # The party gate refuses a target that is neither a party member nor the caster's companion.
    with pytest.raises(ValueError):
        await condition_produce.produce_ooc_condition(
            "blessed",
            "divine_bless",
            target_id=stranger,
            target_ids=None,
            caster_row=caster_row,
            caster_id=caster,
            party_member_ids=[caster, ally],
            companion_id=None,
            conn=pool,
        )
