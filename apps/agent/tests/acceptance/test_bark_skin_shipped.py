# proof-family: combat
"""Shipped content coverage for bark skin."""

from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20, _damage_die
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_bark_skin import (
    BARKWALKER,
    SPELL,
    attack_face,
    blow,
    declare,
    effect,
    focus,
    keep_original,
    opening,
    spend,
)
from acceptance.test_bark_skin import fight as fight
from acceptance.test_guardian_intercept import BANDIT, pools
from acceptance.test_opportunity_strike import participant
from acceptance.test_slippery_restrain import mock_combat_agent_factory as mock_combat_agent_factory

from db_mutations_resonance import read_player_resonance

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("scenario", ["reload", "library_reload"])
async def test_applied_hit_survives_reload(fight: GnasherHarness, scenario: str) -> None:
    expected = attack_face(fight, BANDIT, 2)
    face, total, ac = expected
    followup, _, _ = attack_face(fight, BARKWALKER, 1)
    before = await pools(fight)
    focus_before = await focus(fight)
    await declare(fight, BANDIT, BARKWALKER)
    with (
        patch("check_resolution.dice_roll", side_effect=[_d20(face), _d20(7), _d20(followup)]) as dice,
        patch("check_resolution_attack.dice_roll", return_value=_damage_die(7)) as damage,
    ):
        window, original = await opening(fight, expected)
        ability_id = await spend(fight, window, "primal" if scenario == "library_reload" else "warden")
        paused = await fight.command("resolve_phase", {})
        offer = paused["fate_offer"]
        assert (offer["roller_id"], offer["roll_kind"], offer["die"]) == (fight.players[0], "save", 7)
        state = await fight.reload()
        head = state.held_actions[0]
        saved = head["roll"]["attack_result"]
        assert (saved["roll"], saved["attack_total"], saved["target_ac"], head["roll"]["effective_ac"]) == (
            face,
            total,
            ac + 2,
            ac + 2,
        )
        assert saved["hit"] and saved["damage"] == original["damage"]
        assert participant(state, fight.players[0]).bark_skin_active
        assert effect(head["pending_reaction_packets"], ability_id) == "round_ac_bonus"
        assert (await pools(fight))[0][0] == before[0][0] - original["damage"]
        if scenario == "library_reload":
            from acceptance.defensive_reactions_harness import reload_session

            await reload_session(fight)
            target = fight.players[0]
            assert (
                fight.sd.member_state(target).resonance.current == (await read_player_resonance(target))["current"] == 1
            )
            resumed = await fight.command("resolve_phase", {})
            if reoffered := resumed.get("fate_offer"):
                after_choice = await keep_original(fight, reoffered)
                resumed = {**after_choice, "packets": resumed["packets"] + after_choice["packets"]}
        else:
            resumed = await keep_original(fight, offer)
        packets = resumed["packets"]
        if next_offer := resumed.get("fate_offer"):
            packets += (await keep_original(fight, next_offer))["packets"]
        if (await fight.reload()).round_number == state.round_number:
            packets += await fight.drain()
        assert dice.call_count == 3 and damage.call_count == 1

    attack = blow(packets)
    assert (attack["roll"], attack["attack_total"], attack["target_ac"], attack["damage"]) == (
        face,
        total,
        ac + 2,
        original["damage"],
    )
    assert attack["concentration_broken"] == SPELL
    assert effect(packets, ability_id) == "round_ac_bonus"
    assert (blow(packets, BARKWALKER)["hit"], blow(packets, BARKWALKER)["target_ac"]) == (False, ac + 2)
    assert (await pools(fight))[0][0] == before[0][0] - original["damage"]
    assert await focus(fight) == focus_before - 2
    if scenario == "library_reload":
        target = fight.players[0]
        assert fight.sd.member_state(target).resonance.current == (await read_player_resonance(target))["current"] == 0
