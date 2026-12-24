from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20, _damage_die
from acceptance.test_architect_terrain import set_favor
from acceptance.test_kaelen_iron_resolve_capstone import required_player
from combat.test_marshal_coordinated_assault import assert_attack, assert_pincer, coordinate
from combat.test_marshal_direct_strike import arrange, attack, declare_round, hp, pending, round_packets
from combat.test_marshal_orders import marshal as marshal
from combat.test_marshal_orders import mock_combat_agent_factory as mock_combat_agent_factory
from test_kindra_gift import _live_party

# Kismet's authored Fate offer holds both paired-strike settlements.
pytestmark = pytest.mark.pack_acceptance


@pytest.fixture
async def fate_pair(marshal):
    fight = await arrange(marshal, earlier=True)
    lifecycle = _live_party(fight.sd, *fight.players)
    try:
        yield fight
    finally:
        await lifecycle.aclose()


@pytest.mark.parametrize(("keep", "original"), (("original", 15), ("reroll", 15), ("reroll", 3)))
async def test_fate_keeps_one_second_hit_and_one_deferred_die_after_reload(fate_pair, keep, original) -> None:
    fight = fate_pair
    host, second, first = fight.players
    foe = fight.enemies[0]
    await round_packets(fight, coordinate(host, first, second), attack(first, foe), faces=(2, 16), damage=(("1d8", 4),))
    await set_favor(fight, "kismet", 40)
    await declare_round(fight, attack(second, foe))
    ability = {"id": "kismet_fates_thread"}
    with (
        patch("check_resolution.dice_roll", side_effect=map(_d20, (2, original, 2, 16))) as d20,
        patch("check_resolution_attack.dice_roll", side_effect=map(_damage_die, (4, 3, 5))) as dice,
        patch("combat_damage_settlement.dice_roll", dice),
    ):
        offer = (await fight.command("resolve_phase", {}))["fate_offer"]
        assert offer["roller_id"] == second and offer["die"] == original and host in offer["eligible_followers"]
        assert d20.call_count == 2 and not dice.called and await hp(fight, foe) == 96
        state = await fight.reload()
        assert state.ally_continuation is not None
        cursor = state.ally_continuation["attack"]
        assert cursor["prepared"]["d20"]["advantage"] is True
        assert cursor["attacker_data"]["coordinated_rider"] == (await pending(fight))[second][0]
        ability["offer_id"] = offer["offer_id"]
        reroll = await fight.command("activate", ability)
        assert reroll["reroll"]["die"] == 16 and d20.call_count == 4 and not dice.called
        assert await hp(fight, foe) == 96
        result = await fight.command("activate", {**ability, "keep": keep})
        packet = next(packet for packet in result["packets"] if packet["actor_id"] == second)
        assert_attack(packet, original if keep == "original" else 16, 7)
        pincer = assert_pincer(packet, host, first, second, foe)
        assert pincer["second"]["raw_damage"] == 3 and pincer["first"]["landing"]["damage"] == 5
        assert await hp(fight, foe) == 84 and await pending(fight) == {}
        await fight.drain()
        assert await hp(fight, foe) == 84
    assert [call.args[0] for call in dice.call_args_list] == ["1d8", "1d6", "1d6"]


async def test_deferred_fortitude_hold_reloads_without_repeating_the_attack(fate_pair) -> None:
    fight = fate_pair
    host, second, first = fight.players
    foe = fight.enemies[0]
    state = await fight.reload()
    target = required_player(state, foe)
    target.hp_current = 18
    required_player(state, second).action_pool[0]["critical_save"] = {
        "applies_condition": "deafened",
        "save": "CON",
        "dc": 15,
    }
    target.unholy_fortitude = {"save": "CON", "dc": 10, "increment": 5, "narration_cue": "It rises."}
    await fight.persist()
    await round_packets(fight, coordinate(host, first, second), attack(first, foe), faces=(2, 16), damage=(("1d8", 4),))
    await set_favor(fight, "kismet", 40)
    await declare_round(fight, attack(second, foe))

    async def keep(offer: dict) -> dict:
        return await fight.command(
            "activate", {"id": "kismet_fates_thread", "offer_id": offer["offer_id"], "keep": "original"}
        )

    with (
        patch("check_resolution.dice_roll", side_effect=map(_d20, (2, 20, 7, 2))) as d20,
        patch("check_resolution_attack.dice_roll", side_effect=map(_damage_die, (4, 4, 3, 5))) as dice,
        patch("combat_damage_settlement.dice_roll", dice),
    ):
        swing = (await fight.command("resolve_phase", {}))["fate_offer"]
        assert swing["roll_kind"] == "attack" and swing["roller_id"] == second
        critical = (await keep(swing))["fate_offer"]
        assert critical["roll_kind"] == "save" and critical["roller_id"] == foe and critical["die"] == 7
        save = (await keep(critical))["fate_offer"]
        assert save["roll_kind"] == "save" and save["roller_id"] == foe and save["die"] == 2
        assert await hp(fight, foe) == 3 and await pending(fight) == {}
        result = await keep(save)
        packet = next(packet for packet in result["packets"] if packet["actor_id"] == second)
        pincer = assert_pincer(packet, host, first, second, foe, critical=True)
        assert pincer["first"]["landing"]["unholy_fortitude"]["success"] is False
        assert packet["critical_save"]["roll"] == 7
        assert packet["target_fallen"] and await hp(fight, foe) == 0
        await fight.drain()
    assert d20.call_count == 4
    assert [call.args[0] for call in dice.call_args_list] == ["1d8", "1d8", "2d6", "1d6"]
