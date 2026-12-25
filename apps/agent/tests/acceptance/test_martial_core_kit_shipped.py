# proof-family: combat
"""Shipped content coverage for martial core kit."""

from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20, _damage_die
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_architect_fight import fight as fight
from acceptance.test_architect_fight import pos
from acceptance.test_martial_core_kit import weapon_attack
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory

import combat_spatial

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("immune", [False, True])
async def test_shield_bash_respects_legendary_resistance_and_stun_immunity(fight: GnasherHarness, immune: bool) -> None:
    actor = fight.players[0]
    state = await fight.reload()
    assert state.family_records.get("architect") is not None
    foe = state.family_records["architect"]["owner_id"]
    target = state.get_participant(foe)
    assert target is not None
    if immune:
        target.condition_immunities["stunned"] = "test worn protection"
    state.family_records["architect"]["reaction_round"] = state.round_number
    combat_spatial.place(state, foe, pos(5))
    combat_spatial.place(state, actor, pos(0))
    await fight.persist()
    await fight.command(
        "declare_phase",
        {
            "declarations": [
                weapon_attack(actor, foe, "shield_bash"),
            ]
        },
    )
    with (
        patch("check_resolution.dice_roll", side_effect=[_d20(19), _d20(1)]),
        patch("check_resolution_attack.dice_roll", return_value=_damage_die(4)),
    ):
        packets = await fight.drain()
    receipt = next(packet for packet in packets if packet["actor_id"] == actor)
    assert receipt["damage"] > 0
    assert receipt["save_success"] is not immune
    assert receipt["save_roll"] == 1 and "save_total" in receipt
    assert {"save_type", "save_dc", "rally_bonuses"}.isdisjoint(receipt)
    assert receipt.get("success_override") == (None if immune else "Legendary Resistance")
    assert receipt["condition_immune" if immune else "condition_resisted"] == "stunned"
    target = (await fight.reload()).get_participant(foe)
    assert target is not None and not target.conditions
    assert target.action_ledger["legendary resistance"]["remaining"] == (3 if immune else 2)
