# proof-family: sessions
import json

import asyncpg
from acceptance.migration_fixtures import run_migration


async def test_migration_preserves_historical_purchases(fresh_migrated_db):
    conn = await asyncpg.connect(fresh_migrated_db)
    try:
        async with conn.transaction():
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
