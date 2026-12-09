"""Read materials from the database so preflight and allocation share the catalog authority."""

import json
from unittest.mock import AsyncMock, patch

import materials

VALID_MATERIAL_DATA = {
    "id": "iron_ore",
    "name": "Iron Ore",
    "category": "metal",
    "tier": 1,
    "rarity": "common",
    "source": "Mined from hill seams.",
    "weight": 2.0,
    "description": "Rust-streaked rock.",
}


class TestGetMaterial:
    @patch("db._cache_set")
    @patch("db.get_pool")
    @patch("db._cache_get")
    async def test_returns_parsed_material_on_cache_miss(self, cache_get, get_pool, cache_set):
        cache_get.return_value = None

        pool = AsyncMock()
        pool.fetchrow = AsyncMock(return_value={"data": json.dumps(VALID_MATERIAL_DATA)})
        get_pool.return_value = pool

        result = await materials.get_material("iron_ore")
        assert result == {"id": "iron_ore", "category": "metal", "tier": 1}
        cache_set.assert_awaited_once()

    @patch("db._cache_set")
    @patch("db.get_pool")
    @patch("db._cache_get")
    async def test_returns_none_for_unknown_material(self, cache_get, get_pool, cache_set):
        cache_get.return_value = None
        pool = AsyncMock()
        pool.fetchrow = AsyncMock(return_value=None)
        get_pool.return_value = pool
        assert await materials.get_material("nope") is None

    @patch("db._cache_set")
    @patch("db.get_pool")
    @patch("db._cache_get")
    async def test_serves_cached_parsed_material(self, cache_get, get_pool, cache_set):
        cached = {"id": "iron_ore", "category": "metal", "tier": 1}
        cache_get.return_value = json.dumps(cached)
        assert await materials.get_material("iron_ore") == cached


class TestGetMaterialsCatalog:
    @patch("db._cache_set")
    @patch("db.get_pool")
    @patch("db._cache_get")
    async def test_builds_id_to_category_tier_map(self, cache_get, get_pool, cache_set):
        cache_get.return_value = None

        pool = AsyncMock()
        pool.fetch = AsyncMock(
            return_value=[
                {"id": "iron_ore", "data": json.dumps(VALID_MATERIAL_DATA)},
                {
                    "id": "oak_wood",
                    "data": json.dumps({**VALID_MATERIAL_DATA, "id": "oak_wood", "category": "wood", "tier": 2}),
                },
            ]
        )
        get_pool.return_value = pool

        catalog = await materials.get_materials_catalog()
        assert catalog["iron_ore"] == {"id": "iron_ore", "category": "metal", "tier": 1}
        assert catalog["oak_wood"]["category"] == "wood"
        assert catalog["oak_wood"]["tier"] == 2
