# proof-family: combat
"""Shipped content coverage for enemy opportunity attacks."""

from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20, _damage_die
from acceptance._enemy_opportunity_helpers import (
    declare,
    move,
    resolve_allies,
    strikes,
)
from acceptance._enemy_opportunity_helpers import (
    fight as fight,
)
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_architect_entomb import favor
from acceptance.test_architect_fight import pos
from acceptance.test_enemy_opportunity_attacks import GUARDIAN
from acceptance.test_opportunity_strike import participant, reconnect
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory

from combat_spatial import require_spatial

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("fight", [GUARDIAN], indirect=True)
@pytest.mark.parametrize("fallen", [False, True])
async def test_mortaen_raises_ac_against_the_opportunity(fight: GnasherHarness, fallen: bool) -> None:
    mover, ally = fight.players
    state = await fight.reload()
    guardian = participant(state, mover)
    if fallen:
        participant(state, ally).hp_current = 0
        participant(state, ally).is_fallen = True
        await fight.persist()
    sword = next(action for action in participant(state, "bandit").action_pool if action["name"] == "Short Sword")
    await declare(fight, move(mover, 20))
    with (
        patch("check_resolution.dice_roll", return_value=_d20(guardian.ac - sword["to_hit"])),
        patch("check_resolution_attack.dice_roll", return_value=_damage_die(4)),
    ):
        (strike,) = strikes(await resolve_allies(fight))
    assert strike["attack_total"] == guardian.ac
    assert strike["target_ac"] == guardian.ac + fallen
    assert strike["mortaen_ac_bonus"] == int(fallen)
    assert strike["mortaen_ac_clause_id"] == ("mortaen_threshold_shield" if fallen else None)
    assert strike["hit"] is not fallen and strike["damage"] == (0 if fallen else 4)
    assert require_spatial(await fight.reload())["positions"][mover] == pos(20)


async def test_hostile_fate_roll_reloads_at_the_boundary(fight: GnasherHarness) -> None:
    mover = fight.players[0]
    await favor(fight)
    await declare(fight, move(mover, 20))
    with (
        patch("check_resolution.dice_roll", return_value=_d20(18)) as rolls,
        patch("check_resolution_attack.dice_roll", return_value=_damage_die(4)) as damage,
    ):
        first = await fight.command("resolve_phase", {})
        assert first["fate_offer"]["roller_id"] == "bandit"
        await reconnect(fight)
        assert require_spatial(await fight.reload())["positions"][mover] == pos(5)
        damage.assert_not_called()
        (strike,) = strikes(await resolve_allies(fight))
    rolls.assert_called_once()
    damage.assert_called_once()
    assert strike["hit"] and strike["damage"] == 4
    assert require_spatial(await fight.reload())["positions"][mover] == pos(20)
