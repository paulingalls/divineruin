# proof-family: combat
"""Shipped content coverage for strike riders guards."""

import pytest
from acceptance._enemy_opportunity_helpers import declare
from acceptance._strike_riders_fixtures import study_refuses_nonstanding_foes
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_architect_entomb import favor
from acceptance.test_martial_core_kit import weapon_attack
from acceptance.test_opportunity_strike import participant
from acceptance.test_self_buff_electives import discovered, receipt, stamina
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_strike_riders import CRIPPLING, STUDY, enter_ambush, marker, restart, rolls, study
from acceptance.test_strike_riders import rogue as rogue
from acceptance.test_strike_riders_guards import BRANNOCK, DRAVIK, activate_variant
from weapon_fixtures import DAGGER

import db_queries
from thyra_bramble_wall import GIFT

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("ability", [CRIPPLING, STUDY])
async def test_fate_pause_and_reload_finishes_once(rogue: GnasherHarness, ability: str) -> None:
    actor = rogue.players[0]
    await favor(rogue)
    variant = BRANNOCK if ability == CRIPPLING else DRAVIK
    await activate_variant(rogue, ability, variant)
    foe, _ = await enter_ambush(rogue)
    stamina_before = await stamina(actor)
    if ability == STUDY:
        await declare(rogue, study(actor, foe, action=variant))
        study_receipt = receipt(await rogue.drain(), actor)
        assert study_receipt["variant_id"] == variant
        assert await stamina(actor) == stamina_before - 5
    else:
        assert (await discovered(rogue, ability))["active_variant_id"] == variant
    balance = await stamina(actor)
    player = await db_queries.get_player(actor)
    assert player is not None
    focus = player["focus"]["current"]
    hp_before = participant(await rogue.reload(), foe).hp_current
    await declare(
        rogue, weapon_attack(actor, foe, "crippling_strike" if ability == CRIPPLING else "", weapon=DAGGER["name"])
    )
    with rolls(17) as (d20, damage):
        first = await rogue.command("resolve_phase", {})
        assert first["fate_offer"]["roller_id"] == actor
        state = await restart(rogue)
        assert participant(state, foe).hp_current == hp_before
        assert await stamina(actor) == balance
        assert bool(marker(rogue, actor, "studied_weakness")) is (ability == STUDY)
        damage.assert_not_called()
        finished = await rogue.command("resolve_phase", {})
        hit = receipt(finished["packets"], actor)
    d20.assert_called_once()
    assert hit["hit"]
    if ability == CRIPPLING:
        assert hit["variant_id"] == variant
        assert hit["condition_inflicted"] == "crippled"
        assert await stamina(actor) == balance - 2
        player = await db_queries.get_player(actor)
        assert player is not None and player["focus"]["current"] == focus - 1
    else:
        assert hit["sneak_attack_raw_damage"] == 12
        damage.assert_called_once()
        assert marker(rogue, actor, "studied_weakness") is None
    await restart(rogue)
    await rogue.drain()
    assert participant(await rogue.reload(), foe).hp_current == hp_before - hit["damage"]
    assert await stamina(actor) == balance - (2 if ability == CRIPPLING else 0)


async def test_study_refuses_a_wall(rogue: GnasherHarness) -> None:
    await study_refuses_nonstanding_foes(rogue, "structure", wall_kind=GIFT)
