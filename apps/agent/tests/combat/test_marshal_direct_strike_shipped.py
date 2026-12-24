from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20, _damage_die
from combat.test_marshal_direct_strike import (
    HP,
    arrange,
    assert_ordinary,
    assert_strike,
    assert_unused_direct_strike_dies_with_combat,
    attack,
    declare_round,
    hp,
    order,
    pending,
    round_packets,
)
from combat.test_marshal_orders import marshal as marshal
from combat.test_marshal_orders import mock_combat_agent_factory as mock_combat_agent_factory
from test_kindra_gift import _live_party

# Kismet's offer and the authored Architect's dormant scene supply these lifecycle routes.
pytestmark = pytest.mark.pack_acceptance


@pytest.fixture
async def fate_fight(marshal):
    fight = await arrange(marshal, fate=True)
    lifecycle = _live_party(fight.sd, *fight.players)
    try:
        yield fight
    finally:
        await lifecycle.aclose()


@pytest.mark.parametrize("keep", ("original", "reroll"))
async def test_fate_keeps_one_direct_strike_after_reload(fate_fight, keep) -> None:
    fight = fate_fight
    host, ally, _ = fight.players
    foe = fight.enemies[0]
    await declare_round(fight, order(fight, foe), attack(ally, foe))
    ability = {"id": "kismet_fates_thread"}
    with (
        patch("check_resolution.dice_roll", side_effect=map(_d20, (2, 3, 2, 16))) as d20,
        patch("check_resolution_attack.dice_roll", side_effect=map(_damage_die, (4, 3))) as dice,
    ):
        offer = (await fight.command("resolve_phase", {}))["fate_offer"]
        assert offer["roller_id"] == ally and offer["die"] == 3 and host in offer["eligible_followers"]
        assert d20.call_count == 2 and not dice.called and await hp(fight, foe) == HP
        state = await fight.reload()
        grant = (await pending(fight))[ally][0]
        assert state.ally_continuation is not None
        cursor = state.ally_continuation["attack"]
        assert cursor["prepared"]["d20"]["advantage"] is True
        assert cursor["attacker_data"]["order_rider"] == grant
        ability["offer_id"] = offer["offer_id"]
        reroll = await fight.command("activate", ability)
        assert reroll["reroll"]["die"] == 16 and d20.call_count == 4 and not dice.called
        assert (await pending(fight))[ally] == [grant] and await hp(fight, foe) == HP
        result = await fight.command("activate", {**ability, "keep": keep})
    packet = next(packet for packet in result["packets"] if packet["actor_id"] == ally)
    assert packet["resolved"], packet
    if keep == "original":
        assert_strike(packet, roll=3, damage=0, dice=None, raw=0)
        assert not dice.called and await hp(fight, foe) == HP
    else:
        assert_strike(packet)
        assert [call.args[0] for call in dice.call_args_list] == ["1d8", "1d4"]
        assert await hp(fight, foe) == HP - 7
    assert await pending(fight) == {}
    await fight.drain()
    assert_ordinary((await round_packets(fight, attack(ally, foe), faces=(2,)))[ally])


async def test_unused_direct_strike_dies_with_combat(marshal) -> None:
    await assert_unused_direct_strike_dies_with_combat(marshal, architect=True)
