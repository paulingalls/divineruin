import json
from datetime import UTC, datetime

import db_mutations_divine


async def _seed(pool, pid, favor):
    await pool.execute(
        "INSERT INTO players (player_id, data) VALUES ($1, $2::jsonb) "
        "ON CONFLICT (player_id) DO UPDATE SET data = $2::jsonb",
        pid,
        json.dumps({"divine_favor": favor, "hp": {"current": 20, "max": 20}}),
    )


async def _read(pool, pid):
    row = await pool.fetchrow("SELECT data->'divine_favor' AS favor FROM players WHERE player_id=$1", pid)
    favor = row["favor"]
    return json.loads(favor) if isinstance(favor, str) else favor


async def test_gain_round_trip_in_postgres(dev_db_pool):
    pid = "s222_favor_gain"
    await _seed(dev_db_pool, pid, {"patron": "kaelen", "level": 10, "max": 100})
    try:
        stamp = datetime.now(UTC).isoformat()
        await db_mutations_divine.update_divine_favor(pid, 15, last_served_at=stamp, conn=dev_db_pool)
        favor = await _read(dev_db_pool, pid)
        assert (
            await dev_db_pool.fetchval(
                "SELECT (data #>> '{hp,effective_max}')::int FROM players WHERE player_id=$1", pid
            )
            == 25
        )
        assert favor["level"] == 15
        assert datetime.fromisoformat(favor["last_served_at"]) == datetime.fromisoformat(stamp)
    finally:
        await dev_db_pool.execute("DELETE FROM players WHERE player_id=$1", pid)


async def test_non_gain_preserves_timestamp_in_postgres(dev_db_pool):
    pid = "s222_favor_loss"
    stamp = "2026-09-01T00:00:00+00:00"
    await _seed(dev_db_pool, pid, {"patron": "kaelen", "level": 10, "max": 100, "last_served_at": stamp})
    try:
        await db_mutations_divine.update_divine_favor(pid, 0, conn=dev_db_pool)
        favor = await _read(dev_db_pool, pid)
        assert favor["level"] == 0
        assert favor["last_served_at"] == stamp
    finally:
        await dev_db_pool.execute("DELETE FROM players WHERE player_id=$1", pid)
