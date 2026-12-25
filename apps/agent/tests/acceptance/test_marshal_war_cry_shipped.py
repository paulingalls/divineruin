# proof-family: combat
"""Shipped content coverage for marshal war cry."""

from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_architect_entomb import favor
from acceptance.test_marshal_war_cry import CRY, declare, kael, rallies, save_spy
from acceptance.test_marshal_war_cry import fight as fight
from acceptance.test_self_buff_electives import receipt, stamina
from acceptance.test_still_anchors import fresh_session
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_war_cry import bandits, frightened, point

import combat_spatial
import conditions

pytestmark = pytest.mark.pack_acceptance


async def test_recipient_outcomes_and_payment_survive_reload(fight: GnasherHarness) -> None:
    marshal, ally = fight.players
    state = await fight.reload()
    first, second, far, deaf = bandits(state)
    actor = state.get_participant(marshal)
    assert actor is not None
    actor.conditions = conditions.apply_condition(actor.conditions, "charmed", source=deaf.id)
    await fight.persist()
    await favor(fight)
    before = await stamina(marshal)
    await declare(fight)
    with patch("check_resolution.dice_roll", return_value=_d20(1)), save_spy() as saves:
        pending = await fight.command("resolve_phase", {})
        assert pending["fate_offer"]["roller_id"] == first.id
        assert not pending["packets"] and not rallies(await fight.reload())
        assert await stamina(marshal) == before - 3
        response = await fight.command(
            "activate", {"id": "kismet_fates_thread", "offer_id": pending["fate_offer"]["offer_id"], "keep": "original"}
        )
        assert response["fate_offer"]["roller_id"] == second.id and not response["packets"]
        saved = await fight.reload()
        assert not rallies(saved)
        assert saved.ally_continuation is not None
        step = saved.ally_continuation["steps"][CRY]
        assert step["cost_paid"] and step["target_ids"] == [first.id, second.id]
        [finalized] = step["condition_results"]
        assert (finalized["target_id"], finalized["save_success"]) == (first.id, False)
        assert await stamina(marshal) == before - 3

        saved.participants.reverse()
        for target in (far.id, deaf.id):
            combat_spatial.place(saved, target, point(10))
            newcomer = saved.get_participant(target)
            assert newcomer is not None
            newcomer.conditions = conditions.remove_condition(newcomer.conditions, "deafened")
        await fresh_session(fight, await fight.persist())
        result = receipt((await fight.command("resolve_phase", {}))["packets"], marshal)
    assert result["resolved"] and result["condition_targets"] == [first.id, second.id]
    assert [row["target_id"] for row in result["condition_results"]] == [first.id, second.id]
    assert [call.args[0].id for call in saves.call_args_list] == [first.id, second.id]
    assert await stamina(marshal) == before - 3
    finished = await fight.reload()
    assert set(frightened(finished, CRY)) == {first.id, second.id}
    assert all(len(records) == 1 for records in frightened(finished, CRY).values())
    assert set(result["rally_targets"]) == {ally, kael(finished).id}
    assert all(len(records) == 1 for records in rallies(finished).values())
