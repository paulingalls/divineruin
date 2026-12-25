# proof-family: world
"""The Scout's scene record rolls back with the operation that changes it."""

import asyncio
import json
from unittest.mock import patch

import pytest
from acceptance.lost_scout_harness import ENTRANCE, HALL, INNER, SCOUT
from acceptance.test_lost_scout import (
    mock_combat_agent_factory as mock_combat_agent_factory,
)
from acceptance.test_lost_scout import scout as scout
from sample_fixtures import make_context, make_mock_room, published_payloads

import db_mutations
import db_queries
import event_types as E
import scene_state
from combat_end import end_combat
from mode_tools import enter_mode

# Exercises the authored scout residue transaction.
pytestmark = pytest.mark.pack_acceptance


async def test_phase_save_rolls_back_residue_and_retries(scout):
    await scout.start_scout()
    assert (
        await scout.pool.fetchval(
            "SELECT outcome FROM public.scene_state WHERE player_id=$1 AND scene_id='scene_lost_scout'",
            scout.players[0],
        )
        == "fought"
    )
    await scout.declare_scout(scout.defend_action())
    before = await scout.snapshot()
    save = db_mutations.save_combat_state
    writes = []

    async def fail_after_save(*args, **kwargs):
        conn = kwargs["conn"]
        await save(*args, **kwargs)
        writes.append((dict(await scout.scene_record(conn=conn)), await scout.residue_claims(conn=conn)))
        raise RuntimeError("injected Lost Scout phase checkpoint failure")

    with patch("db_mutations.save_combat_state", side_effect=fail_after_save):
        await scout.command("resolve_phase", {}, error=True)
    fought = {"outcome": "fought", "reported": None, "closed": False}
    assert writes == [(fought, 1)]
    assert dict(await scout.scene_record()) == fought
    assert await scout.residue_claims() == 0
    assert await scout.snapshot() == before
    assert "Tam" in (await scout.command("resolve_phase", {}))["scene_residue"]["lost_scout"]
    assert dict(await scout.scene_record()) == fought
    assert await scout.residue_claims() == 1
    await scout.reload()
    assert "scene_residue" not in await scout.command("resolve_phase", {})


async def test_failed_arrival_rolls_back_withdrawal_and_can_retry(scout):
    await scout.search()
    await scout.enter(INNER)
    player_id = scout.players[0]
    before = await db_queries.get_player(player_id)
    events_before = len(published_payloads(scout.sd.room))
    write_location = db_mutations.update_player_location
    provisional = []
    withdrew = {"outcome": "withdrew", "reported": None, "closed": False}

    async def fail_after_write(member_id, location_id, *, conn):
        await write_location(member_id, location_id, conn=conn)
        provisional.append((dict(await scout.scene_record(conn=conn)), await scout.residue_claims(conn=conn)))
        raise RuntimeError("injected Lost Scout arrival failure")

    with patch("db_mutations.update_player_location", fail_after_write):
        await scout.command("move_player", {"destination_id": ENTRANCE}, error=True)
    assert provisional == [(withdrew, 0)]
    assert await scout.scene_record() is None
    assert await scout.residue_claims() == 0
    assert await db_queries.get_player(player_id) == before
    assert scout.sd.location_id == INNER
    assert all(event["type"] != E.LOCATION_CHANGED for event in published_payloads(scout.sd.room)[events_before:])

    assert (await scout.enter(ENTRANCE))["moved"] is True
    assert dict(await scout.scene_record()) == withdrew
    assert await scout.residue_claims() == 0
    await scout.stage_at(HALL)
    offer = await scout.torin()
    assert (await scout.command("select", offer["report_action"]))["outcome"] == "withdrew"


async def test_late_flight_cannot_reopen_a_scout_closed_by_another_room(scout, monkeypatch):
    await scout.start_scout()
    late = make_context(scout.players[0], location_id=INNER, room=make_mock_room())
    await enter_mode(late, "combat", SCOUT, "Follow the Scout.")
    for actor in scout.sd.combat_state.participants:
        if actor.type == "enemy":
            actor.hp_current = 0
            actor.is_fallen = True

    transition = scene_state.transition
    victory_writing = asyncio.Event()
    flight_writing = asyncio.Event()
    victory_committed = asyncio.Event()

    async def interleave(*args, close, outcome, **kwargs):
        if close:
            victory_writing.set()
            await asyncio.wait([flight_ready], timeout=2)
        elif outcome == "fled":
            flight_writing.set()
            await victory_committed.wait()
        await transition(*args, close=close, outcome=outcome, **kwargs)

    async def win():
        receipt = await scout.command("end_combat", {"outcome": "victory"})
        victory_committed.set()
        return receipt

    monkeypatch.setattr(scene_state, "transition", interleave)
    async with asyncio.timeout(10), asyncio.TaskGroup() as rooms:
        flight_ready = rooms.create_task(flight_writing.wait())
        won = rooms.create_task(win())
        await victory_writing.wait()
        fled = rooms.create_task(end_combat(late, "fled"))
        await won
        flight_ready.cancel()
    assert won.result()["outcome"] == "victory"
    assert json.loads(fled.result()[1])["outcome"] == "fled"
    assert dict(await scout.scene_record()) == {"outcome": "fought", "reported": None, "closed": True}
