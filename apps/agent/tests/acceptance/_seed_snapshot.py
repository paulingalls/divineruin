"""Read committed table snapshots for the content seed tests."""

import json
import uuid

import asyncpg
import pytest
from acceptance.test_creature_catalog import seed_content


async def rows(dsn, sql=None):
    conn = await asyncpg.connect(dsn)
    try:
        if sql:
            await conn.execute(sql)
        return {
            table: [
                json.loads(r["row"])
                for r in await conn.fetch(
                    f"SELECT row_to_json(t)::text AS row FROM {table} t ORDER BY row_to_json(t)::text"
                )
            ]
            for table in set(seed_content.TABLE_MAP.values()) | {"player_map_progress"}
        }
    finally:
        await conn.close()


async def row_counts(dsn):
    conn = await asyncpg.connect(dsn)
    try:
        tables = set(seed_content.TABLE_MAP.values()) | {"player_map_progress"}
        return {table: await conn.fetchval(f"SELECT count(*) FROM {table}") for table in tables}
    finally:
        await conn.close()


@pytest.fixture(autouse=True)
def default_mode(monkeypatch):
    monkeypatch.delenv("SEED_PRODUCTION", raising=False)
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", "seed-atomic-" + uuid.uuid4().hex + ":")
