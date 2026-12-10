"""Shared real HTTP and recipe setup for Craft Blessing acceptance."""

import asyncio
from collections import deque
from collections.abc import Iterator
from uuid import uuid4

import asyncpg
import httpx
import pytest
from acceptance._server import mint_server_jwt, start_server

ODD_RECIPE = "wooden_buckler"
BASE_BOUNDS = (901, 1803)
BLESSED_BOUNDS = (675, 1352)
SERVER_LOG: deque[str] = deque(maxlen=200)


@pytest.fixture(scope="module")
def crafting_server(migrated_db: str) -> Iterator[dict[str, str]]:
    async def set_bounds(original: str | None = None) -> str:
        conn = await asyncpg.connect(migrated_db)
        try:
            saved = await conn.fetchval("SELECT data FROM recipes WHERE id = $1", ODD_RECIPE)
            if original is None:
                await conn.execute(
                    "UPDATE recipes SET data = data || jsonb_build_object("
                    "'duration_min_seconds', $2::int, 'duration_max_seconds', $3::int) WHERE id = $1",
                    ODD_RECIPE,
                    *BASE_BOUNDS,
                )
            else:
                await conn.execute("UPDATE recipes SET data = $2 WHERE id = $1", ODD_RECIPE, original)
            return saved
        finally:
            await conn.close()

    original = asyncio.run(set_bounds())
    try:
        yield from start_server(migrated_db, log_tail=SERVER_LOG)
    finally:
        asyncio.run(set_bounds(original))


@pytest.fixture
def blessing_recipe_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", f"craft-blessing:{uuid4().hex}:")


async def post_craft(server: dict[str, str], player_id: str, recipe_id: str) -> httpx.Response:
    async with httpx.AsyncClient(base_url=server["base_url"]) as client:
        return await client.post(
            "/api/activities",
            headers={"Authorization": f"Bearer {mint_server_jwt(player_id)}"},
            json={
                "type": "crafting",
                "parameters": {"recipe_id": recipe_id, "craft_blessing": {"id": "forged", "tier": "Exalted"}},
            },
        )


async def character_home(server: dict[str, str], player_id: str) -> dict:
    async with httpx.AsyncClient(base_url=server["base_url"]) as client:
        response = await client.get(
            f"/api/character/{player_id}", headers={"Authorization": f"Bearer {mint_server_jwt(player_id)}"}
        )
    assert response.status_code == 200, response.text
    return response.json()
