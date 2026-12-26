# proof-family: combat
"""Shipped content coverage for m44 death system capstone."""

from __future__ import annotations

import pytest
from acceptance.play_event_rows import ledger_rows
from acceptance.test_m44_death_system_capstone import _STARTER_ZONE, overkill_resolver, seed_player
from sample_fixtures import make_context, make_mock_room

import combat_end
import combat_phase
import combat_support
import db
import db_mutations
import db_mutations_resurrection as dmr
import db_queries
import resurrection
from combat_events import EventSink
from session_data import CombatParticipant, CombatState

pytestmark = pytest.mark.pack_acceptance


async def test_party_wipe_waives_patron_first_death_others_pay(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    patron_id, payer_id = "cap_m44_c_patron", "cap_m44_c_payer"
    await seed_player(pool, patron_id, divine_favor={"patron": "mortaen"}, death_history={"count": 0, "costs": []})
    await seed_player(pool, payer_id, death_history={"count": 1, "costs": []})  # next = #2 (moderate)
    m1 = await db_queries.get_player(patron_id, conn=pool)
    m2 = await db_queries.get_player(payer_id, conn=pool)
    assert m1 is not None and m2 is not None

    contexts = await resurrection.resurrect_party_on_defeat([m1, m2], combat_cleared=False, conn=pool)
    by_id = {patron_id: contexts[0], payer_id: contexts[1]}
    for player, waived in [(m1, True), (m2, False)]:
        assert await ledger_rows(pool, player["player_id"], "death") == [
            (
                None,
                {
                    "encounter_id": None,
                    "combat_id": None,
                    "location_id": player["location_id"],
                    "level": player["level"],
                    "cost_waived": waived,
                },
            )
        ]
        assert await ledger_rows(pool, player["player_id"], "location") == [
            (None, {"old_location": player["location_id"], "new_location": _STARTER_ZONE})
        ]

    # The Mortaen patron's first-ever death is waived: not counted, no cost — still revived.
    assert by_id[patron_id]["tier"] == "waived" and by_id[patron_id]["attribute_delta"] == 0
    # The non-patron pays independently.
    assert by_id[payer_id]["tier"] == "moderate" and by_id[payer_id]["attribute_delta"] == -1
    # Both revived at ONE shared anchor (the tier-4 starter zone, since they died off-catalog).
    assert by_id[patron_id]["anchor"] == by_id[payer_id]["anchor"] == _STARTER_ZONE

    revived_patron = await db_queries.get_player(patron_id, conn=pool)
    revived_payer = await db_queries.get_player(payer_id, conn=pool)
    assert revived_patron is not None and revived_payer is not None
    assert revived_patron["death_history"]["count"] == 0  # waived: not recorded
    assert revived_payer["death_history"]["count"] == 2  # charged
    assert revived_patron["location_id"] == revived_payer["location_id"] == by_id[patron_id]["anchor"]


async def test_hollowed_rise_destroy_then_mortaen_death(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    player_id = "cap_m44_e"
    hollowed2 = [{"type": "hollowed", "duration": None, "source": "veil", "stage": 2}]
    await seed_player(pool, player_id, conditions=hollowed2)
    ctx = make_context(player_id, location_id="off_catalog_wilds", room=make_mock_room())

    player = CombatParticipant(
        id=player_id,
        name="Kael",
        type="player",
        initiative=15,
        hp_current=8,
        hp_max=40,
        ac=14,
        conditions=list(hollowed2),
    )
    enemy = CombatParticipant(
        id="goblin_a",
        name="Goblin",
        type="enemy",
        initiative=12,
        hp_current=7,
        hp_max=7,
        ac=10,
        action_pool=[{"name": "Scimitar", "damage": "1d6"}],
    )
    cs = CombatState(
        combat_id="combat_cap_m44_e",
        participants=[player, enemy],
        initiative_order=[player_id, "goblin_a"],
        round_number=1,
        current_turn_index=0,
        location_id="off_catalog_wilds",
        beat="resolution",
    )
    ctx.userdata.combat_state = cs

    # The Stage-2 Hollowed player drops to 0 -> rises as a Temporary Hollowed echo (does NOT fall).
    await combat_support._resolve_attack_packet(
        ctx.userdata,
        enemy,
        enemy.action_pool[0],
        player,
        mutations=db_mutations,
        queries=db_queries,
        resolver=overkill_resolver(player),
        conn=pool,
        sink=EventSink(),
    )
    assert player.type == "temporary_hollowed" and player.is_fallen is False
    assert combat_phase._wrap(cs).combat_ended is False  # a live echo blocks combat-end

    # Destroy the echo -> the wrap reports defeat.
    await combat_support._resolve_attack_packet(
        ctx.userdata,
        enemy,
        enemy.action_pool[0],
        player,
        mutations=db_mutations,
        queries=db_queries,
        resolver=overkill_resolver(player),
        conn=pool,
        sink=EventSink(),
    )
    wrap = combat_phase._wrap(cs)
    assert wrap.combat_ended is True and wrap.outcome == "defeat"

    # The defeat router runs the Mortaen death keyed on the player row (Hollowed branch).
    async with pool.acquire() as conn, conn.transaction():
        end_data = await combat_end._end_combat_db(
            ctx.userdata, cs, "defeat", mutations=db_mutations, queries=db_queries, conn=conn, sink=EventSink()
        )
    assert end_data["death_context"]["hollow_killed"] is True

    revived = await db_queries.get_player(player_id, conn=pool)
    assert revived is not None
    assert await dmr.read_hollow_killed(player_id, conn=pool) is True
    assert all(c["type"] != "hollowed" for c in (revived.get("conditions") or []))  # Hollowed cleared
    assert end_data["death_context"]["anchor"] == _STARTER_ZONE  # off-catalog death -> tier-4
    assert revived["location_id"] == end_data["death_context"]["anchor"]
