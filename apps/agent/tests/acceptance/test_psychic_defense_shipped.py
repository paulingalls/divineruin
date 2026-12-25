# proof-family: combat
"""Shipped content coverage for defensive reactions guards."""

from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _damage_die
from acceptance.defensive_reactions_harness import (
    SHIELD,
    THOUGHT,
    action_packet,
    defense_fight,
    hp,
    reaction_packet,
    spend,
)
from acceptance.test_slippery_restrain import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_still_anchors import declare, strike

from check_resolution import D20Roll

pytestmark = pytest.mark.pack_acceptance


async def test_other_reaction_does_not_halve_psychic(reset_db_pool):
    async with defense_fight("mage", "still") as fight:
        (enemy,) = fight.enemies
        action = "Perfect Memory"
        await declare(fight, actor_id=enemy, **strike(fight.players[0], action=action))
        with (
            patch.object(D20Roll, "roll", lambda self, _rng=None: self.evaluate(7 if self.modifier == 12 else 1)),
            patch("check_resolution_attack.dice_roll", return_value=_damage_die(8)),
        ):
            packets = await spend(fight, SHIELD, stage="pre_roll")
            packets += await fight.drain()
        attack = action_packet(packets, enemy, action)
        assert (attack["target_ac"], attack["hit"], attack["damage"]) == (19, True, 8)
        assert await hp(fight) == [92, 100]


@pytest.mark.parametrize("use_reaction", [False, True])
async def test_thought_shield_reports_preventing_all_damage(reset_db_pool, use_reaction):
    async with defense_fight("whisper", "still") as fight:
        (enemy,) = fight.enemies
        action = "Perfect Memory"
        await declare(fight, actor_id=enemy, **strike(fight.players[0], action=action))
        with (
            patch.object(D20Roll, "roll", lambda self, _rng=None: self.evaluate(1 if self.dc == 20 else 15)),
            patch("check_resolution_attack.dice_roll", return_value=_damage_die(1)),
        ):
            packets = await spend(fight, THOUGHT, stage="pre_roll") if use_reaction else []
            packets += await fight.drain()
        attack = action_packet(packets, enemy, action)
        assert (attack["hit"], attack["damage"]) == (True, 0 if use_reaction else 1)
        assert await hp(fight) == [100 if use_reaction else 99, 100]
        if use_reaction:
            receipt = reaction_packet(packets, THOUGHT)
            assert receipt["mechanical_effect"] == "damage_halved"
            assert receipt["damage_prevented"] == 1
