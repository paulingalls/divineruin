import json
import random
from unittest.mock import AsyncMock, MagicMock

import pytest
from inventory_snapshot_fixture import snapshot_query
from livekit.agents.llm import ToolError
from sample_fixtures import craft_bounds_stub, make_context, make_db_mod

from crafting_tools import _start_crafting_project_impl

_CATALOG = {
    "iron_ingot": {"id": "iron_ingot", "category": "metal", "tier": 1},
    "steel_ingot": {"id": "steel_ingot", "category": "metal", "tier": 2},
}


def _recipe(**overrides):
    recipe = {
        "id": "iron_sword",
        "name": "Iron Sword",
        "tier": "trained",
        "workspace_required": "forge",
        "materials": [{"material_id": "iron_ingot", "quantity": 2, "tier_minimum": 1, "substitutable": False}],
        "tainted_materials": False,
        "output_item": "item_iron_sword",
        "crafting_dc": 12,
        "crafting_npc_id": "fixture_artisan",
        "duration_min_seconds": 900,
        "duration_max_seconds": 1800,
    }
    recipe.update(overrides)
    return recipe


def _craft_queries(*, recipe_known=True, tier="expert", materials=None, player_id="player_1"):
    mod = MagicMock()
    player = {"player_id": "player_1", "gold": 15}
    if tier != "untrained":
        player["skill_tiers"] = {"crafting": tier}
    mod.get_player_inventory = AsyncMock(return_value=[])
    mod.get_inventory_snapshot = snapshot_query([])
    mod.get_player = AsyncMock(return_value=player)
    mod.get_player_known_recipe_ids = AsyncMock(return_value={"iron_sword"} if recipe_known else set())
    mod.blessed_craft_bounds = craft_bounds_stub(player_id)
    mod.read_workspace_access = AsyncMock(return_value=["field", "forge"])
    mod.get_player_materials = AsyncMock(return_value=materials or {"iron_ingot": 2})
    return mod


def _activity():
    return MagicMock(claim_activity_slot=AsyncMock(return_value="crafting"))


def _recipes_mod(recipe):
    mod = MagicMock()
    mod.get_recipe = AsyncMock(return_value=recipe)
    mod.require_crafting_npc = AsyncMock()
    return mod


def _materials_mod(catalog=None):
    mod = MagicMock()
    mod.get_materials_catalog = AsyncMock(return_value=catalog or _CATALOG)
    return mod


class TestStartCraftingProject:
    async def test_creates_in_progress_activity_with_spec_parameters(self):
        db_mod, _ = make_db_mod()
        mutations = MagicMock()
        mutations.consume_player_materials = AsyncMock()
        mutations.create_async_activity = AsyncMock(return_value="activity_xyz")
        queries = _craft_queries()
        result = json.loads(
            await _start_crafting_project_impl(
                make_context(),
                "iron_sword",
                db_mod=db_mod,
                queries_mod=queries,
                crafting_queries_mod=queries,
                mutations_mod=mutations,
                activity_mod=_activity(),
                recipes_mod=_recipes_mod(_recipe()),
                materials_mod=_materials_mod(),
                rng=random.Random(1),
            )
        )
        assert result["activity_id"] == "activity_xyz"
        mutations.consume_player_materials.assert_awaited_once()
        assert mutations.consume_player_materials.call_args.args[1] == {"iron_ingot": 2}
        data = mutations.create_async_activity.call_args.args[1]
        assert data["status"] == "in_progress"
        assert data["activity_type"] == "crafting"
        assert {k: v for k, v in data["parameters"].items() if k not in {"workspace_required", "workspace_access"}} == {
            "recipe_id": "iron_sword",
            "npc_id": "fixture_artisan",
            "result_item_id": "item_iron_sword",
            "result_item_name": "Iron Sword",
            "required_materials": ["iron_ingot", "iron_ingot"],
            "dc": 12,
            "crafting_tier": "expert",
            "tainted_materials": False,
        }

    async def test_unknown_recipe_raises(self):
        db_mod, _ = make_db_mod()
        with pytest.raises(ToolError, match="Unknown recipe"):
            queries = _craft_queries()
            await _start_crafting_project_impl(
                make_context(),
                "nope",
                db_mod=db_mod,
                queries_mod=queries,
                crafting_queries_mod=queries,
                mutations_mod=MagicMock(),
                activity_mod=_activity(),
                recipes_mod=_recipes_mod(None),
                materials_mod=_materials_mod(),
            )

    async def test_preflight_gate_failure_raises_with_reason(self):
        db_mod, _ = make_db_mod()
        with pytest.raises(ToolError, match="not known"):
            queries = _craft_queries(recipe_known=False)
            await _start_crafting_project_impl(
                make_context(),
                "iron_sword",
                db_mod=db_mod,
                queries_mod=queries,
                crafting_queries_mod=queries,
                mutations_mod=MagicMock(),
                activity_mod=_activity(),
                recipes_mod=_recipes_mod(_recipe()),
                materials_mod=_materials_mod(),
            )

    async def test_off_tier_recipe_raises_toolerror(self):
        db_mod, _ = make_db_mod()
        mutations = MagicMock()
        mutations.consume_player_materials = AsyncMock()
        mutations.create_async_activity = AsyncMock()
        with pytest.raises(ToolError, match="invalid tier configuration"):
            queries = _craft_queries()
            await _start_crafting_project_impl(
                make_context(),
                "iron_sword",
                db_mod=db_mod,
                queries_mod=queries,
                crafting_queries_mod=queries,
                mutations_mod=mutations,
                activity_mod=_activity(),
                recipes_mod=_recipes_mod(_recipe(tier="legendary")),
                materials_mod=_materials_mod(),
            )
        mutations.consume_player_materials.assert_not_awaited()
        mutations.create_async_activity.assert_not_awaited()

    async def test_allocation_fails_after_preflight_passes(self):
        # Two substitutable metal reqs need 4 units; only 3 metal on hand. The greedy
        # pre-flight Check 4 passes (each req sees 3>=2) but allocate_materials cannot
        # cover 4 disjointly -> ToolError, no activity created.
        recipe = _recipe(
            materials=[
                {"material_id": "iron_ingot", "quantity": 2, "tier_minimum": 1, "substitutable": True},
                {"material_id": "iron_ingot", "quantity": 2, "tier_minimum": 1, "substitutable": True},
            ]
        )
        db_mod, _ = make_db_mod()
        mutations = MagicMock()
        mutations.consume_player_materials = AsyncMock()
        mutations.create_async_activity = AsyncMock()
        with pytest.raises(ToolError):
            queries = _craft_queries(materials={"iron_ingot": 2, "steel_ingot": 1})
            await _start_crafting_project_impl(
                make_context(),
                "iron_sword",
                db_mod=db_mod,
                queries_mod=queries,
                crafting_queries_mod=queries,
                mutations_mod=mutations,
                activity_mod=_activity(),
                recipes_mod=_recipes_mod(recipe),
                materials_mod=_materials_mod(),
            )
        mutations.create_async_activity.assert_not_awaited()
