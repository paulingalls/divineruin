from unittest.mock import patch

import pytest
from _item_heal_fixtures import POTION, heal_roll
from acceptance._capstone_helpers import _d20, _damage_die
from combat.test_marshal_direct_strike import HP, declare_round, hp, pending, round_packets
from combat.test_marshal_field_medic import (
    assert_health,
    battlefield,
    combined,
    heal_receipt,
    inventory_events,
    order,
    quantity,
)
from combat.test_marshal_orders import marshal as marshal
from combat.test_marshal_orders import mock_combat_agent_factory as mock_combat_agent_factory
from test_kindra_gift import _live_party

# Kismet's authored Fate offer holds the attack and item across reload and departure.
pytestmark = pytest.mark.pack_acceptance


@pytest.fixture
async def fate_fight(marshal):
    fight = await battlefield(marshal, fate=True)
    lifecycle = _live_party(fight.sd, *fight.players)
    try:
        yield fight
    finally:
        await lifecycle.aclose()


@pytest.mark.parametrize("keep,face", (("original", 15), ("reroll", 17)))
async def test_fate_held_attack_and_item_settle_once_after_reload(fate_fight, keep, face):
    fight = fate_fight
    source, holder, other = fight.players
    foe = fight.enemies[0]
    await round_packets(fight, await order(fight))
    riders = await pending(fight)
    await declare_round(fight, combined(fight, other))
    events = inventory_events(fight)

    async def assert_held():
        state = await fight.reload()
        assert state.ally_continuation["attack"]
        assert state.pending_declarations[holder]["healing_item"] == {"item_id": POTION, "target_id": other}
        assert state.order_riders == riders
        assert await hp(fight, foe) == HP and await quantity(holder) == 2
        await assert_health(fight, other, 30)
        assert inventory_events(fight) == events

    with (
        patch("check_resolution.dice_roll", side_effect=map(_d20, (15, 17))),
        patch("check_resolution_attack.dice_roll", return_value=_damage_die(4)) as weapon,
        heal_roll(7) as heal,
    ):
        offer = (await fight.command("resolve_phase", {}))["fate_offer"]
        assert offer["roller_id"] == holder and offer["die"] == 15 and source in offer["eligible_followers"]
        await assert_held()
        ability = {"id": "kismet_fates_thread", "offer_id": offer["offer_id"]}
        assert (await fight.command("activate", ability))["reroll"]["die"] == 17
        await assert_held()
        weapon.assert_not_called()
        heal.assert_not_called()
        result = await fight.command("activate", {**ability, "keep": keep})
        (packet,) = [p for p in result["packets"] if p["actor_id"] == holder]
        assert not any("field_medic" in p for p in await fight.drain())
    weapon.assert_called_once_with("1d8", rng=None)
    heal.assert_called_once_with("2d4+2")
    assert packet["roll"] == face and packet["damage"] == 4 and await hp(fight, foe) == HP - 4
    assert heal_receipt(packet, source)["healing_results"][0]["target_id"] == other
    assert await quantity(holder) == 1
    await assert_health(fight, other, 37)
    assert len(inventory_events(fight)) == len(events) + 1
    assert await pending(fight) == {}


async def test_departed_roller_cancels_both_halves_of_the_held_declaration(fate_fight):
    fight = fate_fight
    _, holder, other = fight.players
    await round_packets(fight, await order(fight))
    riders = await pending(fight)
    await declare_round(fight, combined(fight, other))
    events = inventory_events(fight)

    with patch("check_resolution.dice_roll", return_value=_d20(15)), heal_roll(7):
        offer = (await fight.command("resolve_phase", {}))["fate_offer"]
        assert offer["roller_id"] == holder
        assert (await fight.reload()).ally_continuation["attack"]
        owner = fight.sd.multiplayer_owner
        assert owner is not None
        owner.lifecycle.mark_departed(holder)
        result = await fight.command(
            "activate", {"id": "kismet_fates_thread", "offer_id": offer["offer_id"], "keep": "original"}
        )
    (packet,) = [p for p in result["packets"] if p["actor_id"] == holder]
    assert packet["outcome"] == "cancelled"
    assert await quantity(holder) == 2
    assert "field_medic" not in packet and inventory_events(fight) == events
    await assert_health(fight, other, 30)
    assert await pending(fight) == riders
