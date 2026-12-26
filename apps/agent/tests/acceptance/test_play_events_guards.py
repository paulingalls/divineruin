# proof-family: inventory-crafting
"""Ledger rejection rolls craft collection back on both surfaces."""

from types import SimpleNamespace
from uuid import uuid4

import asyncpg
import pytest
from _kismet_fate_fixtures import game_tools
from acceptance._crafted_decision_fixtures import bench as bench
from acceptance._crafted_decision_fixtures import dev_db_pool as dev_db_pool
from acceptance._crafted_decision_fixtures import http, packets, resolve_club, state, voice
from acceptance._crafted_decision_fixtures import world as world
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.play_event_rows import ledger_rows, refuse_ledger_insert, registered_ledger_session
from acceptance.seeds import seed_player
from acceptance.test_common_bond_crafting import setup
from acceptance.test_crafted_sale_guards import crafting_server as crafting_server
from sample_fixtures import make_context, make_mock_room, published_payloads

import db
import play_events
from db_mutations import update_player_xp
from movement_tools import move_player
from quest_tools import update_quest
from travel_tools import travel
from world_schema import ContentSchemaError


@pytest.mark.parametrize("surface", ["voice", "http"])
async def test_refused_ledger_write_does_not_collect_craft(bench: SimpleNamespace, crafting_server, surface: str):
    await setup(bench, "none", "artificer", trained=True)
    player = bench.ids[0]
    activity = await resolve_club(bench)
    before = await state(bench, activity)
    prior_events = await ledger_rows(bench.pool, player, "gold")
    sent = packets(bench)
    diagnostic = "injected craft ledger refusal"
    server, log = crafting_server

    await bench.pool.execute("""
        CREATE FUNCTION reject_craft_ledger() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE check_violation USING MESSAGE = 'injected craft ledger refusal';
        END $$;
        CREATE TRIGGER reject_craft_ledger BEFORE INSERT ON play_events FOR EACH ROW
        WHEN (NEW.kind = 'gold' AND NEW.data->>'source' = 'crafting')
        EXECUTE FUNCTION reject_craft_ledger();
    """)
    try:
        if surface == "voice":
            with pytest.raises(asyncpg.CheckViolationError, match=diagnostic):
                await voice(bench, activity, "sell")
        else:
            response = await http(server, player, activity, "sell")
            assert response.status_code == 500
            assert diagnostic in "\n".join(log)
        assert await state(bench, activity) == before
        assert await ledger_rows(bench.pool, player, "gold") == prior_events
        assert packets(bench) == sent
    finally:
        await bench.pool.execute("DROP TRIGGER reject_craft_ledger ON play_events; DROP FUNCTION reject_craft_ledger()")

    if surface == "voice":
        assert (await voice(bench, activity, "sell"))["status"] == "collected"
    else:
        assert (await http(server, player, activity, "sell")).status_code == 200
    assert len(await ledger_rows(bench.pool, player, "gold")) == len(prior_events) + 1


@pytest.mark.parametrize("bad_field", ["source", "quest_id", "reason"])
async def test_ledger_schema_refuses_prose(bench: SimpleNamespace, bad_field: str):
    player = bench.ids[0]
    before = await bench.pool.fetchval("SELECT data FROM players WHERE player_id=$1", player)
    kind = "quest" if bad_field == "quest_id" else "xp"
    before_events = await ledger_rows(bench.pool, player, kind)
    with pytest.raises(ContentSchemaError, match=f"/data/{bad_field}:"):
        async with db.transaction() as conn:
            if bad_field == "source":
                await update_player_xp(player, 400, 2, conn=conn, award=("Prose reason here", 400, 1))
            elif bad_field == "quest_id":
                await play_events.quest(conn, player, "Prose quest title", None, "step_a")
            else:
                await play_events.append(
                    conn,
                    player,
                    "xp",
                    {
                        "source": "combat",
                        "amount": 400,
                        "level_before": 1,
                        "level_after": 2,
                        "reason": "Story text",
                    },
                )
    assert await bench.pool.fetchval("SELECT data FROM players WHERE player_id=$1", player) == before
    assert await ledger_rows(bench.pool, player, kind) == before_events


@pytest.mark.parametrize(
    ("kind", "verb", "args"),
    [
        ("location", "move_player", {"destination_id": "fixture_path"}),
        ("location", "travel", {"destination_id": "fixture_road", "mode": "compressed", "hours": 4}),
        ("quest", "update_quest", {"quest_id": "fixture_bell", "new_stage_id": 0}),
    ],
)
async def test_refusal_at_travel_walk_and_quest_transactions(reset_db_pool, kind, verb, args):
    pool = await db.get_pool()
    player = f"ledger_{uuid4().hex}"
    origin = "fixture_quay"
    await seed_player(pool, player_id=player, location_id=origin)
    room = make_mock_room()
    sd = make_context(player, location_id=origin, room=room).userdata
    try:
        async with registered_ledger_session(pool, sd) as session_id:
            call = game_tools(sd, move_player, travel, update_quest)
            before = await pool.fetchval("SELECT data FROM players WHERE player_id=$1", player)
            before_packets = published_payloads(room)
            async with refuse_ledger_insert(pool, player, kind) as diagnostic:
                with pytest.raises(asyncpg.CheckViolationError, match=diagnostic):
                    await call(verb, **args)
            assert await pool.fetchval("SELECT data FROM players WHERE player_id=$1", player) == before
            assert sd.location_id == origin
            assert published_payloads(room) == before_packets
            assert not await ledger_rows(pool, player, kind)
            assert not await pool.fetchval("SELECT 1 FROM player_quests WHERE player_id=$1", player)
            await call(verb, **args)
            (entry,) = await ledger_rows(pool, player, kind)
            assert entry[0] == session_id
    finally:
        await pool.execute("DELETE FROM players WHERE player_id=$1", player)
