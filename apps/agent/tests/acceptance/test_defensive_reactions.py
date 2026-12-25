# proof-family: combat
from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _damage_die
from acceptance.combat_harness_helpers import declare, strike
from acceptance.defensive_reactions_harness import (
    BRACE,
    SHIELD,
    action_packet,
    declare_attacks,
    defense_fight,
    hp,
    reaction_packet,
    spend,
)
from acceptance.disruption_reactions_harness import open_stage
from acceptance.test_guardian_intercept import SWORD, tool_receipt
from acceptance.test_slippery_restrain import mock_combat_agent_factory as mock_combat_agent_factory

from check_resolution import D20Roll

LIBRARY_SHIELD = "arcane_shield_spell"


@pytest.mark.parametrize(("incoming", "expected", "constitution"), [(9, 4, 14), (3, 0, 14), (9, 9, 2)])
async def test_brace_reduces_triggering_hit(reset_db_pool, incoming, expected, constitution):
    for use_reaction in (False, True):
        async with defense_fight("warrior", constitution=constitution) as fight:
            enemy, followup = fight.enemies
            target = fight.players[0]
            await declare_attacks(fight, target)
            with (
                patch.object(D20Roll, "roll", lambda self, _rng=None: self.evaluate(15)),
                patch("check_resolution_attack.dice_roll", return_value=_damage_die(incoming)),
                patch("dice.roll", return_value=_damage_die(3)),
            ):
                packets = await spend(fight, BRACE, stage="post_roll") if use_reaction else []
                packets += await fight.drain()
            damage = expected if use_reaction else incoming
            assert action_packet(packets, enemy, SWORD)["damage"] == damage
            assert action_packet(packets, followup, SWORD)["damage"] == incoming
            assert await hp(fight) == [100 - damage - incoming, 100]
            if use_reaction:
                assert reaction_packet(packets, BRACE)["damage_reduction"] == (5 if constitution == 14 else 0)
                assert reaction_packet(packets, BRACE)["damage_prevented"] == incoming - expected


@pytest.mark.parametrize("margin", [1, 2])
async def test_shield_changes_trigger_and_followup(reset_db_pool, margin):
    for use_reaction in (False, True):
        async with defense_fight("mage") as fight:
            target = fight.players[0]
            await declare_attacks(fight, target)
            with (
                patch.object(D20Roll, "roll", lambda self, _rng=None: self.evaluate(16 + margin - self.modifier)),
                patch("check_resolution_attack.dice_roll", return_value=_damage_die(8)),
            ):
                packets = await spend(fight, SHIELD, stage="pre_roll") if use_reaction else []
                packets += await fight.drain()
            for actor in fight.enemies:
                attack = action_packet(packets, actor, SWORD)
                assert (attack["target_ac"], attack["hit"], attack["damage"]) == (
                    (19, False, 0) if use_reaction else (16, True, 8)
                )
            assert await hp(fight) == ([100, 100] if use_reaction else [84, 100])


@pytest.mark.parametrize("shield", [None, SHIELD, LIBRARY_SHIELD])
async def test_shield_protects_followup_after_objection(reset_db_pool, shield):
    library = ((0, shield),) if shield == LIBRARY_SHIELD else ()
    async with defense_fight("artificer" if library else "mage", ally_archetype="diplomat", library=library) as fight:
        mage, diplomat = fight.players
        enemy, followup = fight.enemies
        await declare_attacks(fight, mage)
        with (
            patch.object(D20Roll, "roll", lambda self, _rng=None: self.evaluate(17 - self.modifier)),
            patch("check_resolution_attack.dice_roll", return_value=_damage_die(8)),
            patch("combat_reaction_contest.random.randint", side_effect=[20, 1]),
        ):
            if shield:
                packets = await spend(fight, shield, stage="pre_roll")
            else:
                await open_stage(fight, "pre_roll")
                packets = []
            objection = await tool_receipt(fight, diplomat, "activate", {"id": "diplomat_objection"})
            assert not objection.is_error, objection.output
            packets += await fight.drain()
        assert [packet["actor_id"] for packet in packets if packet.get("hesitated")] == [enemy]
        attack = action_packet(packets, followup, SWORD)
        assert (attack["target_ac"], attack["hit"], attack["damage"]) == ((19, False, 0) if shield else (16, True, 8))
        if shield:
            assert reaction_packet(packets, shield)["ac_bonus"] == 3


async def test_brace_preserves_typed_bonus_damage(reset_db_pool):
    async with defense_fight("warrior", "hollow_knight") as fight:
        enemy = fight.enemies[0]
        await declare(fight, actor_id=enemy, **strike(fight.players[0], action="Corrupted Blade"))
        with (
            patch.object(D20Roll, "roll", lambda self, _rng=None: self.evaluate(15)),
            patch("check_resolution_attack.dice_roll", side_effect=[_damage_die(3), _damage_die(6)]),
            patch("dice.roll", return_value=_damage_die(3)),
        ):
            packets = await spend(fight, BRACE, stage="post_roll")
            packets += await fight.drain()
        attack = action_packet(packets, enemy, "Corrupted Blade")
        assert (attack["damage"], attack["bonus_damage"], attack["bonus_damage_type"]) == (4, 4, "necrotic")
        assert await hp(fight) == [96, 100]
