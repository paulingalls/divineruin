# proof-family: combat
"""Shipped content coverage for counter reactions."""

from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _damage_die
from acceptance.counter_reactions_harness import (
    RETALIATE,
    RIPOSTE,
    SHIELD_ITEM,
    SIDESTEP,
    WEAPON,
    counter_fight,
    react,
    shield_hits,
)
from acceptance.defensive_reactions_harness import (
    action_packet,
    hp,
    player_row,
    reaction_packet,
    reload_session,
)
from acceptance.test_architect_entomb import favor
from acceptance.test_architect_fight import pos
from acceptance.test_bark_skin import keep_original
from acceptance.test_guardian_intercept import SWORD
from acceptance.test_opportunity_strike import participant
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_still_anchors import strike

from check_resolution import D20Roll
from combat_spatial import position

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("ability", [RETALIATE, RIPOSTE, SIDESTEP], ids=["retaliating_shield", "riposte", "sidestep"])
async def test_counter_survives_fate_reload(reset_db_pool, ability):
    shield = ability == RETALIATE
    riposte = ability == RIPOSTE
    enemy_type = "hollow_knight" if shield or riposte else "bandit"
    gear = SHIELD_ITEM if shield else WEAPON if riposte else None
    async with counter_fight(
        ability, reach=10 if ability == SIDESTEP else 5, gear=gear, enemy_type=enemy_type
    ) as fight:
        reactor, ally = fight.players
        enemy, lookout = fight.enemies
        state = await fight.reload()
        action = participant(state, enemy).action_pool[0]["name"]
        participant(state, enemy).hp_current = 3 if gear else 16
        stamina = (await player_row(reactor))["stamina"]["current"]
        shield_before = await shield_hits(reactor) if shield else 0
        await fight.persist()
        await favor(fight)
        await fight.command(
            "declare_phase",
            {
                "declarations": [
                    {"actor_id": enemy, **strike(reactor, action=action)},
                    {"actor_id": lookout, **strike(ally, action=SWORD)},
                ]
            },
        )
        packets = []
        offers = []
        spent = False
        weapon_use = None
        round_before = state.round_number
        rolls = iter((1, 17, 2, 15) if riposte else (15, 2, 15) if shield else (15, 15))
        with (
            patch.object(D20Roll, "roll", lambda self, _rng=None: self.evaluate(next(rolls))),
            patch("check_resolution_attack.dice_roll", return_value=_damage_die(4)),
            patch("dice.roll", return_value=_damage_die(5)) as retaliation_die,
        ):
            for _ in range(14):
                result = await fight.command("resolve_phase", {})
                packets += result["packets"]
                for _ in range(6):
                    if not (offer := result.get("fate_offer")):
                        break
                    roll_key = (offer["roll_kind"], offer["roller_id"])
                    if riposte and roll_key == ("attack", lookout):
                        weapon_use = (
                            fight.sd.member_state(reactor).weapon_used,
                            fight.sd.member_state(ally).weapon_used,
                        )
                    if spent and roll_key not in offers:
                        offers.append(roll_key)
                        if offer["roller_id"] == enemy and offer["roll_kind"] == "save" and shield:
                            assert await hp(fight) == [92, 100]
                            assert await shield_hits(reactor) == shield_before - 1
                        if ability == SIDESTEP:
                            assert position((await fight.reload()).spatial, reactor) == pos(10)
                        await reload_session(fight)
                        result = await fight.command("resolve_phase", {})
                    else:
                        result = await keep_original(fight, offer)
                    packets += result["packets"]
                else:
                    pytest.fail("The held roll did not resume.")
                window = result["next"]["waiting_on"]
                if not spent and window and ability in {reaction["id"] for reaction in window["reactions"]}:
                    await react(fight, ability, **({"destination": pos(10)} if ability == SIDESTEP else {}))
                    await reload_session(fight)
                    spent = True
                if (await fight.reload()).round_number != round_before:
                    break
            else:
                pytest.fail("The held counter did not finish the round.")
        assert spent
        original = action_packet(packets, enemy, action)
        assert original["hit"] is not riposte
        assert action_packet(packets, lookout, SWORD)["hit"]
        receipt = reaction_packet(packets, ability)
        assert (await player_row(reactor))["stamina"]["current"] == stamina - (3 if riposte else 2)
        state = await fight.reload()
        if gear:
            assert ("save", enemy) in offers
            counter = receipt["counter_attack"]
            assert not counter["unholy_fortitude"]["success"]
            assert participant(state, enemy).hp_current == 0
            assert counter["target_id"] == enemy and counter["actor_id"] == reactor
            if shield:
                retaliation_die.assert_called_once_with("1d6")
                assert await shield_hits(reactor) == shield_before - 1
                assert await hp(fight) == [92, 96]
            else:
                assert ("attack", reactor) in offers
                assert counter["roll"] == 17 and await hp(fight) == [100, 96]
                assert weapon_use == (True, False)
        else:
            assert ("attack", enemy) in offers
            assert receipt["movement"]["destination"] == position(state.spatial, reactor) == pos(10)
            assert await hp(fight) == [96, 96]
