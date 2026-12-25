# proof-family: combat
"""Shipped content coverage for spell damage riders."""

import pytest
from acceptance._enemy_opportunity_helpers import fight as fight
from acceptance._spell_hostile_condition_helpers import dev_db_pool as dev_db_pool
from acceptance._spell_hostile_condition_helpers import receipt
from acceptance.test_architect_fight import isolated_content_cache as isolated_content_cache
from acceptance.test_architect_fight import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_architect_fight import pos
from acceptance.test_architect_reaction import archers as archers
from acceptance.test_architect_reaction import bow, cast, teach
from acceptance.test_architect_reaction import declare as declare_archers
from acceptance.test_spell_damage_riders import SPARK
from combat.test_spell_damage_lands import spell_fight as spell_fight
from voice_condition_fixtures import participant

import combat_spatial

pytestmark = pytest.mark.pack_acceptance


async def test_spark_suppresses_reactive_architecture_until_caster_starts(archers, rolls):
    caster, early, late = archers.players
    await teach(archers, SPARK)
    state = await archers.reload()
    owner = state.family_records["architect"]["owner_id"]
    for actor, initiative, position in (
        (early, 20, pos(-45, 25)),
        (caster, 15, pos(-25, 45)),
        (late, 10, pos(-50, 25)),
    ):
        participant(state, actor).initiative = initiative
        combat_spatial.place(state, actor, position)
    await archers.persist()
    await declare_archers(archers, bow(early, owner), cast(caster, SPARK, owner))
    with rolls({20: [20, 20], 6: [4, 4], 4: [4] * 8}):
        packets = await archers.drain()
    pre = next(p for p in packets if p["actor_id"] == early)
    assert pre["target_id"] == pre["reactive_architecture"]["wall_id"]
    assert receipt(packets, caster)["damage_result"]["damage"] > 0
    before = await archers.reload()

    await declare_archers(archers, bow(early, owner), bow(late, owner))
    with rolls({20: [20, 20], 6: [4] * 4}):
        result = await archers.command("resolve_phase", {})
    packets = {p["actor_id"]: p for p in result["packets"]}
    assert packets[early]["target"] == participant(before, owner).name
    assert "reactive_architecture" not in packets[early]
    wall = packets[late]["reactive_architecture"]["wall_id"]
    assert packets[late]["target_id"] == wall
    after = await archers.reload()
    assert after.family_records["architect"]["reaction_round"] == before.round_number
    assert 30 - participant(after, wall).hp_current == packets[late]["damage"] > 0
    assert participant(before, owner).hp_current - participant(after, owner).hp_current == packets[early]["damage"]
