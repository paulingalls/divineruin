from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20, _damage_die
from acceptance.test_architect_terrain import set_favor
from combat.test_marshal_direct_strike import attack, declare_round, hp, pending, round_packets
from combat.test_marshal_orders import SACRIFICE
from combat.test_marshal_orders import marshal as marshal
from combat.test_marshal_orders import mock_combat_agent_factory as mock_combat_agent_factory
from combat.test_marshal_sacrifice_play import (
    FATE,
    HP,
    PAYMENT,
    arrange_sacrifice,
    assert_ally_hp,
    assert_cost_paid,
    assert_crit,
    assert_miss,
    payment_receipt,
    sacrifice,
)
from test_kindra_gift import _live_party

import db_mutations_concentration

# Kismet's authored Fate offer holds the concentration and attack settlements.
pytestmark = pytest.mark.pack_acceptance


@pytest.fixture
async def fate_fight(marshal):
    fight = await arrange_sacrifice(marshal, extra_attack=True)
    await set_favor(fight, "kismet", 40)
    await fight.pool.execute(
        """UPDATE players SET data=data || '{"patron_gifts":{"kismet_lucky":{"spent":true}}}'::jsonb
        WHERE player_id=$1""",
        fight.players[0],
    )
    lifecycle = _live_party(fight.sd, *fight.players)
    try:
        yield fight
    finally:
        await lifecycle.aclose()


async def test_payment_settles_once_when_concentration_is_fate_held(fate_fight) -> None:
    fight = fate_fight
    host, ally, _ = fight.players
    spell = "divine_bless"
    await db_mutations_concentration.update_player_concentration(ally, spell)
    fight.sd.member_state(ally).concentration.spell_id = spell
    await declare_round(fight, sacrifice(fight))
    with (
        patch("dice.roll", return_value=_damage_die(PAYMENT)) as payment,
        patch("check_resolution.dice_roll", return_value=_d20(2)) as d20,
    ):
        offer = (await fight.command("resolve_phase", {}))["fate_offer"]
        assert (offer["roll_kind"], offer["roller_id"], offer["die"]) == ("save", ally, 2)
        await assert_ally_hp(fight, HP - PAYMENT)
        state = await fight.reload()
        assert state.ally_continuation["steps"]["sacrifice_payment"]["damage_receipt"]["response"]["damage"] == PAYMENT
        assert not state.order_riders
        result = await fight.command("activate", {"id": FATE, "offer_id": offer["offer_id"], "keep": "original"})
        packet = next(p for p in result["packets"] if p["actor_id"] == host)
        assert payment_receipt(packet, ally)["concentration_broken"] == spell
        assert packet["rally_grant"]["marshal_id"] == host
        [rider] = (await pending(fight))[ally]
        assert rider["order_id"] == SACRIFICE and packet["order_rider_grant"]["replaced"] is None
        assert all(p.get("action") != SACRIFICE for p in await fight.drain())
        await assert_ally_hp(fight, HP - PAYMENT)
        await assert_cost_paid(fight)
        payment.assert_called_once_with("2d6")
        assert d20.call_count == 1


@pytest.mark.parametrize("keep", ["original", "reroll"])
async def test_fate_held_attack_spends_rider_on_one_landing(fate_fight, keep) -> None:
    fight = fate_fight
    host, ally, _ = fight.players
    foe = fight.enemies[0]
    with patch("dice.roll", return_value=_damage_die(PAYMENT)):
        await round_packets(fight, sacrifice(fight))
    [grant] = (await pending(fight)).get(ally, [])
    await declare_round(fight, attack(ally, foe))
    with (
        patch("check_resolution.dice_roll", side_effect=map(_d20, (2, 3, 2))) as d20,
        patch("check_resolution_attack.dice_roll", side_effect=map(_damage_die, (4, 5))) as weapon,
    ):
        offer = (await fight.command("resolve_phase", {}))["fate_offer"]
        assert (offer["roll_kind"], offer["roller_id"], offer["die"]) == ("attack", ally, 2)
        state = await fight.reload()
        assert state.order_riders[ally] == [grant]
        assert state.ally_continuation["attack"]["attacker_data"]["sacrifice_rider"] == grant
        assert not weapon.called and await hp(fight, foe) == HP
        ability = {"id": FATE, "offer_id": offer["offer_id"]}
        assert (await fight.command("activate", ability))["reroll"]["die"] == 3
        assert not weapon.called and (await pending(fight))[ally] == [grant]
        result = await fight.command("activate", {**ability, "keep": keep})
        first, followup = next(p for p in result["packets"] if p["actor_id"] == ally)["attacks"]
        assert_crit(first, host, 3 if keep == "reroll" else 2)
        assert_miss(followup)
        await fight.drain()
    assert d20.call_count == 3
    assert [call.args[0] for call in weapon.call_args_list] == ["1d8", "1d8"]
    assert await pending(fight) == {}
    assert await hp(fight, foe) == HP - 10
