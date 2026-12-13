import pytest
from _patron_engine_fixtures import configure
from _unbound_path_fixtures import row
from _unbound_path_fixtures import world as world
from _zhael_fate_fixtures import (
    STEALTH,
    fallen_fate_roller,
    fate_party,
    game_tools,
    open_offer,
    seat_follower,
    stealth_uses,
)
from acceptance.test_kaelen_iron_resolve_capstone import required_player
from test_zhael_fate import FATE, dice_events

import db_mutations
from activate_tools import activate
from check_tools import check

# Zhael's authored entitlement and fate receipts behavior.
pytestmark = pytest.mark.pack_acceptance


async def test_fate_keeps_the_death_save_reroll(world):
    pid = world.ids[0]
    async with fallen_fate_roller(world) as (state, faller, call):
        with world.rolls({20: [1, 20]}):
            _, offer = await open_offer(call, "request_death_save", kind="death_save", roller=pid)
            assert offer["die"] == 1 and "dead" not in offer
            assert not dice_events(world)
            assert (await row(world, 0))["hp"]["current"] == 0
            held = await db_mutations.load_combat_state(state.combat_id)
            assert faller.death_save_failures == required_player(held, pid).death_save_failures == 2
            choice = {"id": FATE, "offer_id": offer["offer_id"]}
            shown = await call("activate", **choice)
            assert shown["reroll"]["die"] == 20 and not dice_events(world)
            kept = await call("activate", **choice, keep="reroll")
        assert kept["revived"]
        [packet] = dice_events(world)
        assert packet["roll_type"] == "death_save"
        assert (packet["roll"], packet["modifier"], packet["total"], packet["success"]) == (20, 0, 20, True)
        assert (await row(world, 0))["hp"]["current"] == 1
        stored = await db_mutations.load_combat_state(state.combat_id)
        revived = required_player(stored, pid)
        assert (revived.hp_current, revived.is_fallen, revived.death_save_failures, revived.death_save_successes) == (
            1,
            False,
            0,
            0,
        )


async def test_fate_keeps_the_guest_stealth_reroll(world):
    host, guest = world.ids
    session = world.ctx.userdata
    await seat_follower(world, flags={"concealed": False})
    await configure(world, "aelora", "mage", index=1, location_id=session.location_id, flags={"concealed": False})
    call = game_tools(session, check, activate)
    async with fate_party(world) as lifecycle:
        with world.rolls({20: [1, 20]}):
            with session._bind_authenticated_actor(guest, 1, lifecycle.require_authorized):
                _, offer = await open_offer(call, "check", kind="skill", roller=guest, roll=STEALTH)
            assert offer["die"] == 1 and offer["eligible_followers"] == [host]
            assert not (await row(world, 1))["flags"]["concealed"]
            assert await stealth_uses(world, guest) is None
            args = {"id": FATE, "offer_id": offer["offer_id"]}
            with session._bind_authenticated_actor(host, 1, lifecycle.require_authorized):
                shown = await call("activate", **args)
                assert shown["reroll"]["die"] == 20
                result = await call("activate", **args, keep="reroll")
        assert result["roll"] == 20 and (await row(world, 1))["flags"]["concealed"]
        assert not (await row(world, 0))["flags"]["concealed"]
        assert await stealth_uses(world, guest) == 1
        assert await stealth_uses(world, host) is None
