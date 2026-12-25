# proof-family: combat
"""Shipped content coverage for opportunity strike."""

from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20, _damage_die
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_architect_entomb import favor
from acceptance.test_architect_fight import pos
from acceptance.test_opportunity_strike import (
    MOVER,
    STRIKE,
    activate_as,
    advance_to_departure,
    participant,
    reconnect,
    stamina,
)
from acceptance.test_opportunity_strike import fight as fight
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory

from combat_spatial import require_spatial

pytestmark = pytest.mark.pack_acceptance


async def test_reaction_and_hostile_fate_rolls_resume_once(fight: GnasherHarness) -> None:
    warrior, target = fight.players
    await favor(fight)
    with (
        patch("check_resolution.dice_roll", side_effect=[_d20(15), _d20(18)]) as rolls,
        patch("check_resolution_attack.dice_roll", return_value=_damage_die(4)) as damage,
    ):
        assert (await advance_to_departure(fight))["next"]["waiting_on"]["stage"] == "movement"
        await activate_as(fight, warrior)
        result = await fight.command("resolve_phase", {})
        assert result["fate_offer"]["roller_id"] == warrior
        state = await fight.reload()
        assert require_spatial(state)["positions"][MOVER] == pos(5)
        assert state.open_window is None and state.held_actions[0]["roll"] is None
        rolls.assert_called_once()
        damage.assert_not_called()
        cost = await stamina(warrior)
        await reconnect(fight)
        result = await fight.command("resolve_phase", {})
        assert result["fate_offer"]["roller_id"] == MOVER
        state = await fight.reload()
        assert require_spatial(state)["positions"][MOVER] == pos(20)
        (reaction,) = [packet for packet in result["packets"] if packet.get("reaction") == STRIKE]
        assert reaction["hit"] and participant(state, MOVER).hp_current == 16 - reaction["damage"]
        damage.assert_called_once()
        await reconnect(fight)
        result = await fight.command("resolve_phase", {})
        assert result["next"]["waiting_on"]["stage"] == "post_roll"
        packets = result["packets"] + await fight.drain()
    assert await stamina(warrior) == cost
    assert not any(packet.get("reaction") == STRIKE for packet in packets)
    assert rolls.call_count == damage.call_count == 2
    assert participant(await fight.reload(), target).hp_current == 96
