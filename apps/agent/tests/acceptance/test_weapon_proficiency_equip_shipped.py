# proof-family: combat
"""Shipped content coverage for weapon proficiency equip."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20, _damage_die
from acceptance.test_architect_entomb import favor
from acceptance.test_equip_and_electives import enter_fight
from acceptance.test_martial_core_kit import adjacent_foe
from acceptance.test_opportunity_strike import fight as fight
from acceptance.test_still_anchors import fresh_session
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_weapon_proficiency_equip import GREATSWORD, SOURCE, declare_weapon, equip, setup

pytestmark = pytest.mark.pack_acceptance


def test_fate_keeps_prepared_disadvantage_after_reload(harness: SimpleNamespace) -> None:
    async def check() -> None:
        walk = await setup(harness, "mage")
        await equip(walk, GREATSWORD)
        fight = await enter_fight(walk)
        harness.stack.callback(lambda: harness.run_sync(fight.session.aclose()))
        foe = await adjacent_foe(fight)
        state = await fight.reload()
        target = state.get_participant(foe)
        assert target is not None
        target.ac = 5
        await fight.persist()
        await favor(fight)
        await declare_weapon(fight, foe, "Steel Greatsword")
        with (
            patch("check_resolution.dice_roll", side_effect=[_d20(17), _d20(11)]) as rolls,
            patch("check_resolution_attack.dice_roll", return_value=_damage_die(4)) as damage,
        ):
            offer = (await fight.command("resolve_phase", {}))["fate_offer"]
            assert (offer["roller_id"], offer["die"], rolls.call_count) == (walk.player, 11, 2)
            damage.assert_not_called()
            await fresh_session(fight, await fight.reload())
            packets = await fight.drain()
        assert rolls.call_count == 2
        damage.assert_called_once()
        (attack,) = [packet for packet in packets if packet.get("action") == "Steel Greatsword"]
        assert attack["roll"] == 11 and attack["attack_disadvantage_source"] == SOURCE
        target = (await fight.reload()).get_participant(foe)
        assert target is not None and target.hp_current == 100 - attack["damage"]

    harness.run_sync(check())
