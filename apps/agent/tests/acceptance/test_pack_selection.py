# proof-family: catalog-seeding
"""The default pack reaches import-time catalogs, seeded SQL and Redis."""

import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import NoReturn

import httpx
import pytest
from acceptance._idle_chatter import idle_chatter_index, player_id_for_companion_chatter
from acceptance._server import mint_server_jwt, start_server
from acceptance.seeds import seed_player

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


@pytest.fixture(scope="module")
def server(migrated_db: str) -> Iterator[dict[str, str]]:
    yield from start_server(migrated_db)


@pytest.mark.parametrize(
    ("companion_id", "from_companion"),
    [("fixture_rook", True), ("fixture_rook", False), ("fixture_kite", True)],
    ids=["rook", "ambient", "kite"],
)
async def test_fixture_catchup_draws_seeded_idle_chatter(
    reset_db_pool: str, server: dict[str, str], companion_id: str, from_companion: bool
) -> None:
    pool = await db.get_pool()
    profile = json.loads(await pool.fetchval("SELECT data FROM companions WHERE id = $1", companion_id))
    ambient = json.loads(await pool.fetchval("SELECT data FROM prompt_world WHERE id = 'prompt_world'"))[
        "ambient_idle_chatter"
    ]
    companion_lines = profile["idle_chatter"]
    lines = companion_lines + ambient
    player_id = player_id_for_companion_chatter(len(companion_lines), len(lines), companion=from_companion)
    try:
        await seed_player(pool, player_id=player_id, class_=profile["complements"][0], location_id="fixture_quay")
        async with httpx.AsyncClient(base_url=server["base_url"]) as client:
            before = datetime.now(UTC).hour
            response = await client.get(
                "/api/catchup", headers={"Authorization": "Bearer " + mint_server_jwt(player_id)}
            )
            after = datetime.now(UTC).hour
        assert response.status_code == 200, response.text
        (idle,) = [item for item in response.json()["items"] if item["type"] == "companion_idle"]
        expected_pool, excluded_pool = (companion_lines, ambient) if from_companion else (ambient, companion_lines)
        assert idle["summary"] in expected_pool and idle["summary"] not in excluded_pool
        assert idle["summary"] in {lines[idle_chatter_index(player_id, hour, len(lines))] for hour in {before, after}}
    finally:
        await pool.execute("DELETE FROM players WHERE player_id = $1", player_id)


async def test_fixture_catchup_resolves_whisper_title_from_gods(reset_db_pool: str, server: dict[str, str]) -> None:
    pool = await db.get_pool()
    player_id = "catchup_whisper_player"
    await seed_player(pool, player_id=player_id, location_id="fixture_quay")
    try:
        await pool.execute(
            "INSERT INTO god_whispers (id, player_id, data) VALUES ($1, $2, $3)",
            "catchup_whisper",
            player_id,
            json.dumps(
                {
                    "deity_id": "kaelen",
                    "status": "pending",
                    "narration_text": "Listen.",
                    "audio_url": "/api/audio/whisper_test.mp3",
                }
            ),
        )
        expected = await pool.fetchval("SELECT data->>'name' FROM gods WHERE god_id = 'kaelen'")
        assert expected
        async with httpx.AsyncClient(base_url=server["base_url"]) as client:
            response = await client.get(
                "/api/catchup", headers={"Authorization": "Bearer " + mint_server_jwt(player_id)}
            )
        assert response.status_code == 200, response.text
        items = response.json()["items"]
        assert [item["title"] for item in items if item["type"] == "god_whisper"] == [expected]
        assert items[0]["type"] == "god_whisper"
        assert items[0]["hasAudio"] is True
    finally:
        await pool.execute("DELETE FROM god_whispers WHERE player_id = $1", player_id)
        await pool.execute("DELETE FROM players WHERE player_id = $1", player_id)
