import json

import pytest
from _kismet_fate_fixtures import (
    STEALTH,
    fallen_fate_roller,
    fate_party,
    game_tools,
    open_offer,
    seat_follower,
    stealth_uses,
)
from _patron_engine_fixtures import configure
from _unbound_path_fixtures import row
from _unbound_path_fixtures import world as world
from acceptance.play_event_rows import ledger_rows, registered_ledger_session
from acceptance.test_kaelen_iron_resolve_capstone import required_player
from livekit.agents.llm import ToolError
from test_kismet_fate import FATE, dice_events

import db_activity_queries
import db_mutations
from activate_tools import activate
from check_tools import check
from combat_turn import consume_legendary_action
from session_tools import record_story_moment

# Requires the shipped kismet_fates_thread row.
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
    await configure(world, "kindra", "mage", index=1, location_id=session.location_id, flags={"concealed": False})
    call = game_tools(session, check, activate, consume_legendary_action)
    async with registered_ledger_session(world.pool, session, guest) as session_id, fate_party(world) as lifecycle:
        with world.rolls({20: [1, 20]}):
            with session._bind_authenticated_actor(guest, 1, lifecycle.require_authorized):
                _, offer = await open_offer(call, "check", kind="skill", roller=guest, roll=STEALTH)
                pending = session.fate_offer
                with pytest.raises(ToolError, match="Finish the held Fate choice before using this combat action"):
                    await call("consume_legendary_action", boss_id="unused", action_id="", target_id="", reshape=[])
                assert session.fate_offer is pending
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
    for actor, expected in [
        (guest, [("check", "ok"), ("consume_legendary_action", "refused")]),
        (host, [("activate", "ok"), ("activate", "ok")]),
    ]:
        assert [
            (link, event["name"], event["outcome"]) for link, event in await ledger_rows(world.pool, actor, "tool")
        ] == [(session_id, name, outcome) for name, outcome in expected]


async def test_database_failure_stays_raised_when_fate_attaches_its_receipt(world, monkeypatch):
    player = world.ids[0]
    session = world.ctx.userdata
    call = game_tools(session, record_story_moment)
    message = "That's taking longer than expected. Let me try again..."

    async def broken_query(*args):
        raise TimeoutError("private database failure")

    monkeypatch.setattr(db_activity_queries, "count_session_story_moments", broken_query)
    async with registered_ledger_session(world.pool, session) as session_id, fallen_fate_roller(world) as (_, _, roll):
        with world.rolls({20: 10}):
            await open_offer(roll, "request_death_save", kind="death_save", roller=player)
        with pytest.raises(ToolError) as failure:
            await call("record_story_moment", moment_key="combat", description="after settling Fate")
        receipt = json.loads(str(failure.value))
        assert receipt["error"] == message and receipt["settled_fate"]
        assert session.fate_offer is None

    assert [
        (link, event["name"], event["outcome"]) for link, event in await ledger_rows(world.pool, player, "tool")
    ] == [(session_id, "request_death_save", "ok"), (session_id, "record_story_moment", "raised")]
