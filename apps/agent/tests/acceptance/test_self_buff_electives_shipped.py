# proof-family: combat
"""Shipped content coverage for self buff electives."""

from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20, _damage_die
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_architect_entomb import favor
from acceptance.test_martial_core_kit import weapon_attack
from acceptance.test_self_buff_electives import PRECISION, declare, enter_bandit_fight, equip, receipt, stamina
from acceptance.test_self_buff_electives import electives as electives
from acceptance.test_still_anchors import fresh_session
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory

import db_mutations

pytestmark = pytest.mark.pack_acceptance


async def test_precision_resumes_without_rolling_or_paying_twice(electives: GnasherHarness) -> None:
    actor = electives.players[0]
    await equip(electives, PRECISION)
    await db_mutations.set_player_flag(actor, "extra_attack", True)
    foe = await enter_bandit_fight(electives)
    await favor(electives)
    before = await stamina(actor)
    await declare(electives, weapon_attack(actor, foe, "precision_strike"))
    with (
        patch("check_resolution.dice_roll", side_effect=map(_d20, [2, 18, 3, 17])) as rolls,
        patch("check_resolution_attack.dice_roll", return_value=_damage_die(4)),
    ):
        first = await electives.command("resolve_phase", {})
        assert first["fate_offer"]["roller_id"] == actor
        assert rolls.call_count == 2
        assert await stamina(actor) == before - 3
        await fresh_session(electives, await electives.reload())
        second = await electives.command("resolve_phase", {})
        assert second["fate_offer"]["roller_id"] == actor
        assert rolls.call_count == 4
        finished = await electives.command("resolve_phase", {})
        result = receipt(finished["settled_fate"]["packets"], actor)
    assert [swing["roll"] for swing in result["attacks"]] == [18, 17]
    assert rolls.call_count == 4
    assert await stamina(actor) == before - 3
