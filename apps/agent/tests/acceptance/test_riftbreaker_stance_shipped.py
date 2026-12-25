# proof-family: combat
"""Shipped content coverage for iron stance."""

from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20, _damage_die
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_iron_stance import WILDS_LOCATION, ability, declare, place_foe, stance
from acceptance.test_iron_stance import walk as walk
from acceptance.test_martial_core_kit import enter
from acceptance.test_opportunity_strike import participant
from acceptance.test_self_buff_electives import condition_types, defend, receipt
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("walk", [("hollow_riftbreaker_boss", WILDS_LOCATION)], indirect=True)
async def test_damaging_save_lands_once(walk: GnasherHarness) -> None:
    await enter(walk)
    actor = walk.players[0]
    foe = await place_foe(walk, "hollow_riftbreaker")
    await declare(walk, stance(actor), ability(foe, "Corruption Wave", actor))
    with (
        patch("check_resolution.dice_roll", side_effect=map(_d20, [19, 19, 2, 2])),
        patch("combat_enemy_action.dice_roll", return_value=_damage_die(11)),
    ):
        packets = await walk.drain()
    wave = next(row for row in packets if row.get("action") == "Corruption Wave")
    target = next(row for row in wave["targets"] if row["target_id"] == actor)
    assert not target["save_success"]
    assert target["damage"] == 5
    assert participant(await walk.reload(), actor).hp_current == 95
    assert "poisoned" in await condition_types(walk, actor)

    await declare(walk, defend(actor))
    with (
        patch("check_resolution.dice_roll", return_value=_d20(2)) as rolls,
        patch("combat_riftbreaker.dice.roll", return_value=_damage_die(4)),
    ):
        start = receipt(await walk.drain(), actor)["turn_start_effects"][0]
    assert rolls.call_count == len(walk.players)
    assert start["source_id"] == foe and start["damage"] == 2
    assert "iron_stance" not in await condition_types(walk, actor)
