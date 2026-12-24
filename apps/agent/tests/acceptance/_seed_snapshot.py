"""Read committed table snapshots for the content seed tests."""

import asyncio
import json
import os
import uuid
from unittest.mock import patch

import asyncpg
import pytest
from acceptance.test_creature_catalog import seed_content

# isort: split
import seed_policy  # type: ignore[import-not-found]


async def seed_local_release(dsn: str) -> None:
    with patch.dict(os.environ, {"DATABASE_URL": dsn, "SEED_PRODUCTION": "0", "CONTENT_RELEASE": ""}):
        await seed_content.main()


@pytest.fixture(scope="module")
def local_release(migrated_db: str) -> None:
    asyncio.run(seed_local_release(migrated_db))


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
            for table in set(seed_policy.TABLE_MAP.values()) | {"player_map_progress"}
        }
    finally:
        await conn.close()


async def row_counts(dsn):
    conn = await asyncpg.connect(dsn)
    try:
        tables = set(seed_policy.TABLE_MAP.values()) | {"player_map_progress"}
        counts = {
            table: await conn.fetchval(f"SELECT count(*) FROM {table}") for table in tables | {"content_releases"}
        }
        counts["snapshot_schemas"] = await conn.fetchval(
            "SELECT count(*) FROM pg_namespace WHERE nspname LIKE 'content_r%'"
        )
        return counts
    finally:
        await conn.close()


async def release_history(dsn: str) -> list[asyncpg.Record]:
    conn = await asyncpg.connect(dsn)
    try:
        return await conn.fetch("SELECT * FROM content_releases ORDER BY id")
    finally:
        await conn.close()


def release_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RELEASE_VERSION", "test-release")
    monkeypatch.setenv("CONTENT_APPLIED_BY", "test@localhost")
    monkeypatch.delenv("CONTENT_RELEASE", raising=False)


def production_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEED_PRODUCTION", "1")
    release_metadata(monkeypatch)


@pytest.fixture(autouse=True)
def default_mode(monkeypatch):
    release_metadata(monkeypatch)
    monkeypatch.delenv("SEED_PRODUCTION", raising=False)
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", "seed-atomic-" + uuid.uuid4().hex + ":")
