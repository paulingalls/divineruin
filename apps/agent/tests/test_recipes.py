import json
from unittest.mock import AsyncMock, patch

import pytest

import recipes

VALID_RECIPE_DATA = {
    "id": "iron_sword",
    "name": "Iron Sword",
    "category": "weapon",
    "tier": "trained",
    "materials": [{"material_id": "iron_ingot", "quantity": 2, "tier_minimum": 1, "substitutable": True}],
    "optional_materials": [{"material_id": "leather_strip", "quantity": 1, "tier_minimum": 1, "substitutable": False}],
    "tainted_materials": False,
    "workspace_required": "forge",
    "crafting_dc": 13,
    "crafting_npc_id": "fixture_artisan",
    "time": "4 hours",
    "duration_min_seconds": 14400,
    "duration_max_seconds": 28800,
    "output_item": "iron_sword",
    "output_quantity": 1,
    "study_cost": 2,
    "discovery_sources": ["blacksmith_npc"],
    "narration_cues": {
        "success": "Sparks fly as the blade takes shape.",
        "failure": "The metal cracks and the work is wasted.",
    },
}


def _parsed(recipe_id: str, data: dict) -> dict:
    """The expected parsed recipe: data plus the id from the row key."""
    return {**data, "id": recipe_id}


class TestGetRecipe:
    @pytest.mark.asyncio
    async def test_queries_db_on_miss_and_caches_parsed(self):
        mock_pool = AsyncMock()
        mock_pool.fetchrow = AsyncMock(return_value={"data": json.dumps(VALID_RECIPE_DATA)})

        with patch("db._cache_get", new_callable=AsyncMock, return_value=None):
            with patch("db._cache_set", new_callable=AsyncMock) as mock_cache_set:
                with patch("db.get_pool", return_value=mock_pool):
                    result = await recipes.get_recipe("iron_sword")

        expected = _parsed("iron_sword", VALID_RECIPE_DATA)
        assert result == expected
        mock_pool.fetchrow.assert_awaited_once_with("SELECT data FROM recipes WHERE id = $1", "iron_sword")
        mock_cache_set.assert_awaited_once_with("recipe:iron_sword", json.dumps(expected))

    @pytest.mark.asyncio
    async def test_second_call_hits_cache_not_db(self):
        expected = _parsed("iron_sword", VALID_RECIPE_DATA)
        mock_pool = AsyncMock()
        mock_pool.fetchrow = AsyncMock(return_value={"data": json.dumps(VALID_RECIPE_DATA)})
        cache_get = AsyncMock(side_effect=[None, json.dumps(expected)])

        with patch("db._cache_get", cache_get):
            with patch("db._cache_set", new_callable=AsyncMock):
                with patch("db.get_pool", return_value=mock_pool):
                    first = await recipes.get_recipe("iron_sword")
                    second = await recipes.get_recipe("iron_sword")

        assert first == expected
        assert second == expected
        mock_pool.fetchrow.assert_awaited_once()  # DB hit only on the miss

    @pytest.mark.asyncio
    async def test_returns_cached_directly(self):
        expected = _parsed("iron_sword", VALID_RECIPE_DATA)
        with patch("db._cache_get", new_callable=AsyncMock, return_value=json.dumps(expected)) as cg:
            result = await recipes.get_recipe("iron_sword")
        assert result == expected
        cg.assert_awaited_once_with("recipe:iron_sword")

    @pytest.mark.asyncio
    async def test_returns_none_when_absent(self):
        mock_pool = AsyncMock()
        mock_pool.fetchrow = AsyncMock(return_value=None)
        with patch("db._cache_get", new_callable=AsyncMock, return_value=None):
            with patch("db.get_pool", return_value=mock_pool):
                result = await recipes.get_recipe("mithril_blade")
        assert result is None


class TestListRecipes:
    @pytest.mark.asyncio
    async def test_queries_db_on_miss_and_caches_all(self):
        rows = [
            {"id": "iron_sword", "data": json.dumps(VALID_RECIPE_DATA)},
            {"id": "oak_shield", "data": json.dumps({**VALID_RECIPE_DATA, "name": "Oak Shield"})},
        ]
        mock_pool = AsyncMock()
        mock_pool.fetch = AsyncMock(return_value=rows)

        with patch("db._cache_get", new_callable=AsyncMock, return_value=None):
            with patch("db._cache_set", new_callable=AsyncMock) as mock_cache_set:
                with patch("db.get_pool", return_value=mock_pool):
                    result = await recipes.list_recipes()

        expected = [
            _parsed("iron_sword", VALID_RECIPE_DATA),
            _parsed("oak_shield", {**VALID_RECIPE_DATA, "name": "Oak Shield"}),
        ]
        assert result == expected
        mock_pool.fetch.assert_awaited_once_with("SELECT id, data FROM recipes ORDER BY id")
        mock_cache_set.assert_awaited_once_with("recipes:all", json.dumps(expected))

    @pytest.mark.asyncio
    async def test_returns_cached_directly(self):
        expected = [_parsed("iron_sword", VALID_RECIPE_DATA)]
        with patch("db._cache_get", new_callable=AsyncMock, return_value=json.dumps(expected)) as cg:
            result = await recipes.list_recipes()
        assert result == expected
        cg.assert_awaited_once_with("recipes:all")
