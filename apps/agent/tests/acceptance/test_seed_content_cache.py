# proof-family: catalog-seeding
"""Reseeding retires content caches while preserving live state."""

import asyncio
import json
import os
import uuid
from pathlib import Path

import asyncpg
import pytest
import redis.asyncio as aioredis
from _seed_drift import refresh_seeded_catalog
from acceptance._seed_snapshot import production_mode, release_metadata
from acceptance.test_creature_catalog import seed_content
from db_reset import reset_db_globals
from pack_files import pack_file, scratch_pack

import db
from db_content_queries import get_all_locations, get_location
from hollowed_hallucinations import get_hollowed_hallucinations


@pytest.mark.parametrize("writer", ["production", "local", "drift"])
def test_reseed_retires_cached_content(
    fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, writer: str
) -> None:
    prefix = "seed-cache-" + uuid.uuid4().hex + ":"
    location_id = "seed_cache_" + uuid.uuid4().hex
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    if writer == "production":
        production_mode(monkeypatch)
    else:
        release_metadata(monkeypatch)
        monkeypatch.setenv("SEED_PRODUCTION", "")
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", prefix)
    scratch_pack(tmp_path, monkeypatch)
    path = pack_file("locations.json")
    locations = json.loads(path.read_text())
    location = dict(
        locations[0],
        id=location_id,
        exits={},
        description="Before reseed",
        map_position={**locations[0]["map_position"], "x": 1, "y": 1},
    )
    locations.append(location)
    path.write_text(json.dumps(locations))

    hallucination_path = pack_file("hollowed_hallucinations.json")
    hallucinations = json.loads(hallucination_path.read_text())
    first = min(hallucinations, key=lambda row: row["id"])

    async def check() -> None:
        await reset_db_globals()
        client = aioredis.from_url(os.environ["REDIS_URL"], decode_responses=True)
        try:
            await seed_content.main()
            cached = await get_location(location_id)
            assert cached is not None and cached["description"] == "Before reseed"
            assert (await get_all_locations())[location_id]["description"] == "Before reseed"
            assert (await get_hollowed_hallucinations())[0] == first
            cached_row = await client.get(prefix + "location:" + location_id)
            assert cached_row is not None and json.loads(cached_row)["description"] == "Before reseed"
            assert await client.exists(prefix + "locations:all")
            await db.close_all()
            await client.set(prefix + "session:keep", "live session", ex=60)
            await client.set(prefix + "player:keep", "live player", ex=60)
            location["description"] = "After reseed"
            path.write_text(json.dumps(locations))
            first["description"] = "A distant knock comes from under your skin."
            hallucination_path.write_text(json.dumps(hallucinations))
            if writer == "drift":
                await refresh_seeded_catalog(fresh_migrated_db)
            else:
                await seed_content.main()
            refreshed = await get_location(location_id)
            assert refreshed is not None and refreshed["description"] == "After reseed"
            assert (await get_hollowed_hallucinations())[0] == first
            assert await client.get(prefix + "locations:all") is None
            assert await client.get(prefix + "session:keep") == "live session"
            assert await client.get(prefix + "player:keep") == "live player"
        finally:
            await db.close_all()
            async for key in client.scan_iter(match=prefix + "*"):
                await client.delete(key)
            await client.delete("location:" + location_id)
            await client.aclose()

    asyncio.run(check())


@pytest.mark.parametrize(
    ("mode", "redis_url", "diagnostic"),
    [
        pytest.param("", None, "REDIS_URL is required for content-cache invalidation", id="missing-url"),
        pytest.param("", "redis://127.0.0.1:1", "Valkey content-cache invalidation failed", id="unreachable"),
        pytest.param("0", None, None, id="template"),
    ],
)
def test_reseed_commits_rows_when_cache_is_unavailable(
    fresh_migrated_db: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
    mode: str,
    redis_url: str | None,
    diagnostic: str | None,
) -> None:
    release_metadata(monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    monkeypatch.setenv("SEED_PRODUCTION", mode)
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", "seed-cache-" + uuid.uuid4().hex + ":")
    if redis_url is None:
        monkeypatch.delenv("REDIS_URL", raising=False)
    else:
        monkeypatch.setenv("REDIS_URL", redis_url)
    scratch_pack(tmp_path, monkeypatch)
    location = json.loads(pack_file("locations.json").read_text())[0]

    async def check() -> None:
        if diagnostic is None:
            await seed_content.main()
        else:
            with pytest.raises(RuntimeError, match="Valkey content-cache invalidation failed"):
                await seed_content.main()
            assert diagnostic in capfd.readouterr().err
        conn = await asyncpg.connect(fresh_migrated_db)
        try:
            description = await conn.fetchval(
                "SELECT data->>'description' FROM locations WHERE id = $1", location["id"]
            )
            assert description == location["description"]
        finally:
            await conn.close()

    asyncio.run(check())
