# proof-family: combat
"""Shipped content coverage for spell damage riders guards."""

import pytest
from acceptance._catalog_cutover_helpers import started as started
from acceptance._enemy_opportunity_helpers import declare, move, resolve_allies, strikes
from acceptance._enemy_opportunity_helpers import fight as fight
from acceptance._spell_hostile_condition_helpers import dev_db_pool as dev_db_pool
from acceptance.test_architect_fight import isolated_content_cache as isolated_content_cache
from acceptance.test_architect_fight import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_architect_fight import pos
from acceptance.test_architect_reaction import archers as archers
from acceptance.test_architect_reaction import cast
from acceptance.test_spell_damage_riders import SPARK
from acceptance.test_vanish_guards import veil
from combat.test_spell_damage_lands import spell_fight as spell_fight
from voice_condition_fixtures import participant

import character_spells
import combat_spatial

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("fight", [{"bandit": "hollow_gnasher", "player": {"class": "rogue"}}], indirect=True)
async def test_concealment_survives_spark_expiring_on_a_packetless_turn(fight, rolls):
    mover, caster = fight.players
    await fight.pool.execute(
        "UPDATE players SET data=jsonb_set(data,'{class}',to_jsonb('mage'::text)) WHERE player_id=$1", caster
    )
    await character_spells.record_learned(caster, SPARK, "discovery")
    state = await fight.reload()
    participant(state, mover).initiative = 20
    participant(state, caster).initiative = 15
    combat_spatial.place(state, caster, pos(3))
    await fight.persist()
    await declare(fight, cast(caster, SPARK, "bandit"))
    with rolls({20: [18], 4: [4] * 2}):
        await fight.drain()
    assert participant(await fight.reload(), "bandit").conditions[0]["type"] == "reactions_suppressed"
    await veil(fight)

    await fight.command("declare_phase", {"declarations": [move(mover, 20)]})
    with rolls({}):
        packets = await resolve_allies(fight)
    assert not strikes(packets)
    state = await fight.reload()
    assert state.spatial["positions"][mover] == pos(20)
    assert not state.reactions_available["bandit"]["spent"]
    assert not participant(state, "bandit").conditions
    await fight.drain()

    state = await fight.reload()
    combat_spatial.place(state, mover, pos(3))
    await fight.persist()
    await declare(fight, move(mover, 20), move(caster, 20))
    with rolls({20: [18], 8: [4]}):
        packets = await resolve_allies(fight)
    assert [strike["target_id"] for strike in strikes(packets)] == [caster]
    assert (await fight.reload()).spatial["positions"][mover] == pos(20)
