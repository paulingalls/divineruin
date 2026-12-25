# proof-family: combat
"""Shipped content coverage for vanish guards."""

from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20, _damage_die
from acceptance._enemy_opportunity_helpers import move, strikes
from acceptance.gnasher_harness import GnasherHarness
from acceptance.seeds import seed_known_spells
from acceptance.test_architect_fight import pos
from acceptance.test_self_buff_electives import bandit_attack, declare, enter_bandit_fight, receipt
from acceptance.test_still_anchors import fresh_session
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_taunt import attack as taunt_attack
from acceptance.test_taunt import fight as fight
from acceptance.test_taunt import land_taunt
from acceptance.test_vanish import refuse
from acceptance.test_vanish import walk as walk
from acceptance.test_vanish_guards import veil

import combat_spatial
import db_queries
import reaction_spend

pytestmark = pytest.mark.pack_acceptance


async def test_taunt_releases_its_target_obligation(fight: GnasherHarness) -> None:
    warrior, ally = fight.players
    await land_taunt(fight)
    strike = taunt_attack(fight, ally)
    error = await fight.command("declare_phase", {"declarations": [strike]}, error=True)
    assert "Taunt" in error and warrior in error
    await veil(fight)
    await declare(fight, strike)
    with patch("check_resolution.dice_roll", return_value=_d20(1)):
        assert receipt(await fight.drain(), strike["actor_id"])["hit"] is False


async def test_concealed_move_preserves_enemy_reaction(walk: GnasherHarness) -> None:
    rogue, ally = walk.players
    foe = await enter_bandit_fight(walk)
    await veil(walk)
    state = await walk.reload()
    mover = state.get_participant(rogue)
    assert mover is not None
    mover.initiative = 30
    await walk.persist()
    await declare(walk, move(rogue, -15), move(ally, -15))
    with patch("check_resolution.dice_roll", return_value=_d20(1)) as rolls:
        packets = (await walk.command("resolve_phase", {}))["packets"]
    assert receipt(packets, rogue)["resolved"]
    assert strikes(packets)[0]["target_id"] == ally
    rolls.assert_called_once()
    state = await walk.reload()
    for actor in (rogue, ally):
        assert combat_spatial.position(state.spatial, actor) == pos(-15)
    assert reaction_spend.is_spent(state.reactions_available[foe])


async def test_shadow_veil_cancels_a_strike_resumed_after_its_pre_roll_window(walk: GnasherHarness) -> None:
    rogue, ally = walk.players
    await walk.pool.execute(
        """UPDATE players SET data = data || '{"class":"cleric"}' WHERE player_id = $1""",
        ally,
    )
    foe = await enter_bandit_fight(walk)
    await declare(walk, await bandit_attack(walk, foe, rogue))
    with patch("check_resolution.dice_roll") as rolls:
        for _ in range(2):
            waiting = (await walk.command("resolve_phase", {}))["next"]["waiting_on"]
            if waiting:
                break
        assert waiting["stage"] == "pre_roll"
        assert any(r["actor_id"] == ally and r["id"] == "cleric_shield_of_faith" for r in waiting["reactions"])
        await veil(walk)
        await fresh_session(walk, await walk.reload())
        result = receipt(await walk.drain(), foe)
    rolls.assert_not_called()
    assert not result["resolved"] and "vanished" in result["reason"]


async def test_fireball_reaches_a_concealed_ally_in_its_area(walk: GnasherHarness) -> None:
    rogue, ally = walk.players
    await walk.pool.execute(
        """UPDATE players SET data = data || '{"class":"mage","focus":{"current":15,"max":15}}' WHERE player_id = $1""",
        ally,
    )
    await seed_known_spells(walk.pool, ally, ("arcane_fireball",))
    foe = await enter_bandit_fight(walk)
    state = await walk.reload()
    combat_spatial.place(state, ally, pos(-25))
    await walk.persist()
    await veil(walk)
    await refuse(walk, await bandit_attack(walk, foe, rogue), rogue)
    await declare(
        walk, {"kind": "ability", "actor_id": ally, "action": "arcane_fireball", "targets": [foe], "argument_type": ""}
    )
    with (
        patch("check_resolution.dice_roll", return_value=_d20(1)),
        patch("combat_spell_damage.dice.roll", return_value=_damage_die(24)),
    ):
        cast = receipt(await walk.drain(), ally)["cast"]
    damage = next(d for d in cast["damage_results"] if d["target_id"] == rogue)
    assert not damage["save"]["success"] and damage["damage"] > 0
    row = await db_queries.get_player(rogue)
    assert row is not None and row["hp"]["current"] == 100 - damage["damage"]
