import json
import random
from unittest.mock import AsyncMock, MagicMock

import pytest
from inventory_snapshot_fixture import snapshot_query
from livekit.agents.llm import ToolError
from sample_fixtures import make_context, make_db_mod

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
        "duration_min_seconds": 900,
        "duration_max_seconds": 1800,
    }
    recipe.update(overrides)
    return recipe


def _craft_queries(
    *, recipe_known=True, tier="expert", accessible=None, materials=None, player_class=None, has_lab=False
):
    mod = MagicMock()
    player = {"player_id": "player_1", "gold": 15}
    if tier != "untrained":
        player["skill_tiers"] = {"crafting": tier}
    if player_class is not None:
        player["class"] = player_class
    mod.get_player_inventory = AsyncMock(return_value=[])
    mod.get_inventory_snapshot = snapshot_query([])
    mod.get_player = AsyncMock(return_value=player)
    mod.get_player_known_recipe_ids = AsyncMock(return_value={"iron_sword"} if recipe_known else set())
    mod.get_accessible_workspaces = AsyncMock(return_value=accessible or {"field", "forge"})
    mod.get_player_materials = AsyncMock(return_value=materials or {"iron_ingot": 2})
    mod.first_consumable_stack = AsyncMock(return_value=(None, {"quantity": 1}) if has_lab else None)
    return mod


def _activity():
    return MagicMock(claim_activity_slot=AsyncMock(return_value="crafting"))


def _recipes_mod(recipe):
    mod = MagicMock()
    mod.get_recipe = AsyncMock(return_value=recipe)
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
        result = json.loads(
            await _start_crafting_project_impl(
                make_context(),
                "iron_sword",
                db_mod=db_mod,
                queries_mod=_craft_queries(),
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
        assert data["parameters"] == {
            "recipe_id": "iron_sword",
            "result_item_id": "item_iron_sword",
            "result_item_name": "Iron Sword",
            "required_materials": ["iron_ingot", "iron_ingot"],
            "dc": 12,
            # Resolution gate inputs captured at creation (story-005): the worker
            # passes these to resolve_crafting so it can re-check workspace access +
            # tainted-Expert. workspace_access is the player's accessible set sorted
            # for deterministic JSONB; crafting_tier/tainted_materials feed the gates.
            "workspace_required": "forge",
            "workspace_access": ["field", "forge"],
            "crafting_tier": "expert",
            "tainted_materials": False,
        }
        assert data["duration_min_seconds"] == 900
        assert data["duration_max_seconds"] == 1800

    async def test_unknown_recipe_raises(self):
        db_mod, _ = make_db_mod()
        with pytest.raises(ToolError, match="Unknown recipe"):
            await _start_crafting_project_impl(
                make_context(),
                "nope",
                db_mod=db_mod,
                queries_mod=_craft_queries(),
                mutations_mod=MagicMock(),
                activity_mod=_activity(),
                recipes_mod=_recipes_mod(None),
                materials_mod=_materials_mod(),
            )

    async def test_preflight_gate_failure_raises_with_reason(self):
        db_mod, _ = make_db_mod()
        with pytest.raises(ToolError, match="not known"):
            await _start_crafting_project_impl(
                make_context(),
                "iron_sword",
                db_mod=db_mod,
                queries_mod=_craft_queries(recipe_known=False),
                mutations_mod=MagicMock(),
                activity_mod=_activity(),
                recipes_mod=_recipes_mod(_recipe()),
                materials_mod=_materials_mod(),
            )

    async def test_portable_lab_is_forwarded_to_workspace_lookup(self):
        db_mod, _ = make_db_mod()
        mutations = MagicMock()
        mutations.consume_player_materials = AsyncMock()
        mutations.create_async_activity = AsyncMock(return_value="a2")
        queries = _craft_queries(player_class="artificer", has_lab=True, accessible={"field", "workshop"})
        await _start_crafting_project_impl(
            make_context(),
            "iron_sword",
            db_mod=db_mod,
            queries_mod=queries,
            mutations_mod=mutations,
            activity_mod=_activity(),
            recipes_mod=_recipes_mod(_recipe(workspace_required="workshop")),
            materials_mod=_materials_mod(),
            rng=random.Random(1),
        )
        assert queries.get_accessible_workspaces.call_args.kwargs.get("has_portable_lab") is True

    async def test_off_tier_recipe_raises_toolerror(self):
        db_mod, _ = make_db_mod()
        mutations = MagicMock()
        mutations.consume_player_materials = AsyncMock()
        mutations.create_async_activity = AsyncMock()
        with pytest.raises(ToolError, match="invalid tier configuration"):
            await _start_crafting_project_impl(
                make_context(),
                "iron_sword",
                db_mod=db_mod,
                queries_mod=_craft_queries(),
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
            await _start_crafting_project_impl(
                make_context(),
                "iron_sword",
                db_mod=db_mod,
                queries_mod=_craft_queries(materials={"iron_ingot": 2, "steel_ingot": 1}),
                mutations_mod=mutations,
                activity_mod=_activity(),
                recipes_mod=_recipes_mod(recipe),
                materials_mod=_materials_mod(),
            )
        mutations.create_async_activity.assert_not_awaited()
