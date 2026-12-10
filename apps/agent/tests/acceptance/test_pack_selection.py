"""The default pack reaches import-time catalogs, seeded SQL and Redis."""

import json
import os
from typing import NoReturn

import pytest

import db
from db_content_queries import get_all_locations
from world_regions import gathering_dc, region_ids

_IMPORTED_REGIONS = frozenset(region_ids())


async def test_selected_pack_reaches_catalog_seed_and_cache(
    reset_db_pool: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "fixture_isle" in _IMPORTED_REGIONS
    assert "greyvale" not in _IMPORTED_REGIONS
    assert gathering_dc("fixture_isle") == 11
    pool = await db.get_pool()
    row = await pool.fetchval("SELECT data FROM locations WHERE id = 'fixture_quay'")
    assert row is not None
    assert json.loads(row)["terrain"] == "city"
    assert not await pool.fetchval("SELECT EXISTS(SELECT 1 FROM locations WHERE id = 'accord_market_square')")

    locations = await get_all_locations()
    assert locations["fixture_quay"]["region"] == "fixture_isle"
    assert "accord_market_square" not in locations
    cache = await db.get_redis()
    assert cache is not None
    cached = await cache.get(os.environ.get("CONTENT_CACHE_PREFIX", "") + "locations:all")
    assert cached is not None
    assert json.loads(cached) == locations

    async def unavailable() -> NoReturn:
        pytest.fail("The second location read must use Redis")

    monkeypatch.setattr(db, "get_pool", unavailable)
    assert await get_all_locations() == locations
