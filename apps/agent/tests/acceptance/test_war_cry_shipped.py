# proof-family: combat
"""Shipped content coverage for war cry."""

from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_architect_entomb import favor
from acceptance.test_self_buff_electives import receipt, stamina
from acceptance.test_still_anchors import fresh_session
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_war_cry import WAR_CRY, assert_frightened, assert_outcomes, bandits, declare, frightened
from acceptance.test_war_cry import fight as fight

import check_resolution_save
import combat_ability
import conditions

pytestmark = pytest.mark.pack_acceptance


async def test_war_cry_keeps_finalized_recipients_across_two_reloads(fight: GnasherHarness) -> None:
    actor = fight.players[0]
    state = await fight.reload()
    first, second, third, deafened = bandits(state)
    expected = [first.id, second.id, third.id]
    warrior = state.get_participant(actor)
    assert warrior is not None
    warrior.conditions = conditions.apply_condition(warrior.conditions, "charmed", source=deafened.id)
    await fight.persist()
    await favor(fight)
    before = await stamina(actor)
    await declare(fight, [])
    with (
        patch("check_resolution.dice_roll", side_effect=map(_d20, [1, 20, 1])),
        patch("check_resolution_save.roll_participant_save", wraps=check_resolution_save.roll_participant_save) as roll,
        patch("combat_ability._land_condition_on_one", wraps=combat_ability._land_condition_on_one) as land,
    ):
        pending = (await fight.command("resolve_phase", {}))["fate_offer"]
        assert (pending["roller_id"], pending["roll_kind"]) == (first.id, "save")
        assert await stamina(actor) == before - 5
        assert not frightened(await fight.reload(), WAR_CRY)

        response = await fight.command(
            "activate", {"id": "kismet_fates_thread", "offer_id": pending["offer_id"], "keep": "original"}
        )
        assert response["fate_offer"]["roller_id"] == second.id
        saved = await fight.reload()
        assert_frightened(saved, actor, [first.id])
        assert saved.ally_continuation is not None
        [finalized] = saved.ally_continuation["steps"][WAR_CRY]["condition_results"]
        assert (finalized["target_id"], finalized["save_success"]) == (first.id, False)
        assert await stamina(actor) == before - 5
        saved.participants.reverse()
        fourth = saved.get_participant(deafened.id)
        assert fourth is not None
        fourth.conditions = conditions.remove_condition(fourth.conditions, "deafened")
        await fresh_session(fight, await fight.persist())

        response = await fight.command("resolve_phase", {})
        assert response["fate_offer"]["roller_id"] == third.id
        saved = await fight.reload()
        assert_frightened(saved, actor, [first.id])
        assert await stamina(actor) == before - 5
        await fresh_session(fight, saved)

        finished = await fight.command("resolve_phase", {})
        assert_outcomes(receipt(finished["packets"], actor), expected)
        assert_frightened(await fight.reload(), actor, [first.id, third.id])
        await fight.drain()
    assert [call.args[0].id for call in roll.call_args_list] == expected
    assert [call.args[1] for call in land.call_args_list] == [first.id, third.id]
    assert await stamina(actor) == before - 5
