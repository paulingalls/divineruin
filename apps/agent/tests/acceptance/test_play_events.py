# proof-family: sessions
import asyncio
import json
from uuid import uuid4

import asyncpg
from _kismet_fate_fixtures import game_tools
from acceptance._gate_party import connect_gate_party
from acceptance.migration_fixtures import run_migration
from acceptance.play_event_rows import ledger_rows, registered_ledger_session
from acceptance.seeds import seed_player
from sample_fixtures import make_context, make_mock_room

import db
import play_events
from db_mutations import update_player_location
from movement_tools import move_player
from travel_tools import travel


async def test_migration_preserves_historical_purchases(fresh_migrated_db):
    conn = await asyncpg.connect(fresh_migrated_db)
    try:
        async with conn.transaction():
            await conn.execute("DROP TABLE IF EXISTS fight_members")
            await conn.execute("DROP TABLE IF EXISTS play_events")
            if not await conn.fetchval("SELECT to_regclass('sink_event_log')"):
                await run_migration(conn, "072_sink_event_log.sql")
            await conn.execute("INSERT INTO players (player_id, data) VALUES ('buyer', '{}'), ('guest', '{}')")
            context = {"premiums": [{"name": "exotic", "amount_sp": 3}]}
            await conn.execute(
                """
                INSERT INTO sink_event_log
                    (player_id, sink_category, sink_type, item_id, amount_sp, context, created_at)
                VALUES ('buyer', 'market', 'purchase', 'item_axe', $1, $2, '2024-01-02T03:04:05Z'),
                       ('guest', 'market', 'purchase', 'item_axe', 3, '{}', '2024-01-01T00:00:00Z'),
                       ('buyer', 'market', 'purchase', 'item_axe', $1, $2, '2024-01-02T03:04:05Z')
                """,
                9007199254740993,
                json.dumps(context),
            )
            old = await conn.fetch("SELECT * FROM sink_event_log ORDER BY id")
            await run_migration(conn, "129_play_events.sql")
            assert await conn.fetchval("SELECT to_regclass('sink_event_log')") is None
            new = await conn.fetch("SELECT * FROM play_events ORDER BY id")
            assert len(new) == len(old)
            for before, after in zip(old, new, strict=True):
                assert after["player_id"] == before["player_id"]
                assert after["created_at"] == before["created_at"]
                assert after["session_id"] is None
                assert after["kind"] == "historical_sink"
                assert json.loads(after["data"]) == {
                    **{key: before[key] for key in ("sink_category", "sink_type", "item_id", "amount_sp")},
                    "context": json.loads(before["context"]),
                }
    finally:
        await conn.close()


async def test_live_sessions_keep_their_own_party_arrivals(reset_db_pool, monkeypatch, rolls):
    pool = await db.get_pool()
    quay, cave, path, road, wood = "fixture_quay", "fixture_cave", "fixture_path", "fixture_road", "fixture_wood"
    locations = [cave, quay, quay]
    players = [await seed_player(pool, player_id=f"ledger_{uuid4().hex}", location_id=place) for place in locations]
    host, guest, other = players
    try:
        party = make_context(host, location_id=cave, room=make_mock_room()).userdata
        solo = make_context(other, location_id=quay, room=make_mock_room()).userdata
        async with registered_ledger_session(pool, party), registered_ledger_session(pool, solo):
            await connect_gate_party(party, host, guest, monkeypatch)
            journey = game_tools(party, travel)
            walk = game_tools(solo, move_player)
            with rolls({20: 1}):
                lost = await journey("travel", destination_id=wood, mode="dangerous", hours=12, forced_march=True)
            assert not lost["arrived"]
            assert not await ledger_rows(pool, host, "location")
            assert not await ledger_rows(pool, guest, "location")
            both_arrived = asyncio.Barrier(2)
            record_location = play_events.location

            async def overlap(conn, player, old, new):
                if player in (host, other):
                    await both_arrived.wait()
                await record_location(conn, player, old, new)

            with monkeypatch.context() as overlap_scope:
                overlap_scope.setattr(play_events, "location", overlap)
                async with asyncio.timeout(10):
                    arrived, moved = await asyncio.gather(
                        journey("travel", destination_id=road, mode="compressed", hours=4),
                        walk("move_player", destination_id=path),
                    )
            assert arrived["arrived"] and moved["moved"]
            for player, session, origin, target in [
                (host, party, cave, road),
                (guest, party, quay, road),
                (other, solo, quay, path),
            ]:
                assert await ledger_rows(pool, player, "location") == [
                    (session.session_id, {"old_location": origin, "new_location": target})
                ]
            await update_player_location(guest, cave)
            prior = await ledger_rows(pool, guest, "location")
            with rolls({20: 20}):
                assert (await journey("travel", destination_id=cave, mode="compressed", hours=4))["arrived"]
            assert (await ledger_rows(pool, host, "location"))[-1] == (
                party.session_id,
                {"old_location": road, "new_location": cave},
            )
            assert await ledger_rows(pool, guest, "location") == prior
    finally:
        await pool.execute("DELETE FROM players WHERE player_id = ANY($1)", players)
