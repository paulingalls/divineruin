import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from livekit.agents.llm import ToolError
from sample_fixtures import make_context, make_db_mod

from recipe_tools import _learn_impl, _learn_recipe_impl, _query_recipe_requirements_impl

RECIPE = {
    "id": "iron_sword",
    "name": "Iron Sword",
    "category": "weapon",
    "tier": "trained",
    "materials": [{"material_id": "iron_ingot", "quantity": 2, "tier_minimum": 1, "substitutable": True}],
    "optional_materials": [],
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
    "narration_cues": {"success": "ok", "failure": "no"},
}


def _queries(*, tier="trained", known=2, player=None):
    q = MagicMock()
    if player is None:
        default_player: dict[str, object] = {"player_id": "player_1"}
        if tier != "untrained":
            default_player["skill_tiers"] = {"crafting": tier}
        player = default_player
    q.get_player = AsyncMock(return_value=player)
    q.count_player_known_recipes = AsyncMock(return_value=known)
    return q


def _recipes(recipe=RECIPE):
    r = MagicMock()
    r.get_recipe = AsyncMock(return_value=recipe)
    return r


def _mutations(inserted=True):
    m = MagicMock()
    m.add_player_known_recipe = AsyncMock(return_value=inserted)
    return m


SLOTS = {
    "untrained": {"max_recipe_tier": "basic", "known_recipe_slots": 3},
    "trained": {"max_recipe_tier": "trained", "known_recipe_slots": 8},
    "expert": {"max_recipe_tier": "expert", "known_recipe_slots": 15},
    "master": {"max_recipe_tier": "master", "known_recipe_slots": None},
}


def _slots(slots=SLOTS):
    s = MagicMock()
    s.get_recipe_slots = AsyncMock(return_value=slots)
    return s


class TestLearnRecipe:
    @pytest.mark.asyncio
    async def test_happy_path_locks_player_and_writes(self):
        ctx = make_context()
        db_mod, conn = make_db_mod()
        queries = _queries(tier="trained", known=2)
        mutations = _mutations(inserted=True)
        result = json.loads(
            await _learn_recipe_impl(
                ctx,
                "iron_sword",
                "npc_teaching",
                db_mod=db_mod,
                queries_mod=queries,
                crafting_queries_mod=queries,
                mutations_mod=mutations,
                recipes_mod=_recipes(),
                slots_mod=_slots(),
            )
        )
        assert queries.get_player.await_args.kwargs.get("for_update") is True
        assert queries.get_player.await_args.kwargs.get("conn") is conn
        add_kwargs = mutations.add_player_known_recipe.await_args
        assert add_kwargs.args[:3] == ("player_1", "iron_sword", "npc_teaching")
        assert add_kwargs.kwargs.get("conn") is conn
        assert result["learned"] == "iron_sword"
        assert result["known_count"] == 3

    @pytest.mark.asyncio
    async def test_disallows_interruptions(self):
        ctx = make_context()
        db_mod, _ = make_db_mod()
        queries = _queries()
        await _learn_recipe_impl(
            ctx,
            "iron_sword",
            "npc_teaching",
            db_mod=db_mod,
            queries_mod=queries,
            crafting_queries_mod=queries,
            mutations_mod=_mutations(),
            recipes_mod=_recipes(),
            slots_mod=_slots(),
        )
        ctx.disallow_interruptions.assert_called_once()

    @pytest.mark.asyncio
    async def test_rejects_invalid_learned_via(self):
        ctx = make_context()
        db_mod, _ = make_db_mod()
        with pytest.raises(ToolError, match="learned_via"):
            queries = _queries()
            await _learn_recipe_impl(
                ctx,
                "iron_sword",
                "telepathy",
                db_mod=db_mod,
                queries_mod=queries,
                crafting_queries_mod=queries,
                mutations_mod=_mutations(),
                recipes_mod=_recipes(),
                slots_mod=_slots(),
            )

    @pytest.mark.asyncio
    async def test_unknown_recipe_raises(self):
        ctx = make_context()
        db_mod, _ = make_db_mod()
        with pytest.raises(ToolError, match="recipe"):
            queries = _queries()
            await _learn_recipe_impl(
                ctx,
                "mithril_blade",
                "npc_teaching",
                db_mod=db_mod,
                queries_mod=queries,
                crafting_queries_mod=queries,
                mutations_mod=_mutations(),
                recipes_mod=_recipes(recipe=None),
            )

    @pytest.mark.asyncio
    async def test_unknown_player_raises(self):
        ctx = make_context()
        db_mod, _ = make_db_mod()
        with pytest.raises(ToolError, match="player"):
            queries = _queries(player={})
            await _learn_recipe_impl(
                ctx,
                "iron_sword",
                "npc_teaching",
                db_mod=db_mod,
                queries_mod=queries,
                crafting_queries_mod=queries,
                mutations_mod=_mutations(),
                recipes_mod=_recipes(),
                slots_mod=_slots(),
            )

    @pytest.mark.asyncio
    async def test_over_capacity_raises_and_does_not_write(self):
        ctx = make_context()
        db_mod, _ = make_db_mod()
        mutations = _mutations()
        with pytest.raises(ToolError, match="slots full"):
            queries = _queries(tier="trained", known=8)
            await _learn_recipe_impl(
                ctx,
                "iron_sword",
                "npc_teaching",
                db_mod=db_mod,
                queries_mod=queries,
                crafting_queries_mod=queries,
                mutations_mod=mutations,
                recipes_mod=_recipes(),
                slots_mod=_slots(),
            )
        mutations.add_player_known_recipe.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_recipe_tier_above_crafting_tier_raises(self):
        ctx = make_context()
        db_mod, _ = make_db_mod()
        with pytest.raises(ToolError, match="too advanced"):
            queries = _queries(tier="untrained", known=0)
            await _learn_recipe_impl(
                ctx,
                "iron_sword",
                "npc_teaching",
                db_mod=db_mod,
                queries_mod=queries,
                crafting_queries_mod=queries,
                mutations_mod=_mutations(),
                recipes_mod=_recipes(),
                slots_mod=_slots(),
            )

    @pytest.mark.asyncio
    async def test_missing_slots_row_raises_tool_error_not_value_error(self):
        # A recipe_slots table missing the crafter's tier row is a content bug;
        # the validator would raise ValueError, but the tool must keep its
        # ADR-0002 ToolError shape rather than leaking a raw ValueError.
        ctx = make_context()
        db_mod, _ = make_db_mod()
        mutations = _mutations()
        slots_missing_trained = {k: v for k, v in SLOTS.items() if k != "trained"}
        with pytest.raises(ToolError, match="configuration error"):
            queries = _queries(tier="trained", known=0)
            await _learn_recipe_impl(
                ctx,
                "iron_sword",
                "npc_teaching",
                db_mod=db_mod,
                queries_mod=queries,
                crafting_queries_mod=queries,
                mutations_mod=mutations,
                recipes_mod=_recipes(),
                slots_mod=_slots(slots_missing_trained),
            )
        mutations.add_player_known_recipe.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_already_known_raises(self):
        ctx = make_context()
        db_mod, _ = make_db_mod()
        with pytest.raises(ToolError, match="already"):
            queries = _queries(known=2)
            await _learn_recipe_impl(
                ctx,
                "iron_sword",
                "npc_teaching",
                db_mod=db_mod,
                queries_mod=queries,
                crafting_queries_mod=queries,
                mutations_mod=_mutations(inserted=False),
                recipes_mod=_recipes(),
                slots_mod=_slots(),
            )


class TestLearn:
    @pytest.mark.asyncio
    async def test_recipe_kind_delegates_to_recipe_path(self):
        ctx = make_context()
        db_mod, conn = make_db_mod()
        queries = _queries(tier="trained", known=2)
        mutations = _mutations(inserted=True)
        result = json.loads(
            await _learn_impl(
                ctx,
                "recipe",
                "iron_sword",
                "npc_teaching",
                db_mod=db_mod,
                queries_mod=queries,
                crafting_queries_mod=queries,
                mutations_mod=mutations,
                recipes_mod=_recipes(),
                slots_mod=_slots(),
            )
        )
        assert result["learned"] == "iron_sword"
        assert result["learned_via"] == "npc_teaching"
        add_kwargs = mutations.add_player_known_recipe.await_args
        assert add_kwargs.args[:3] == ("player_1", "iron_sword", "npc_teaching")
        assert add_kwargs.kwargs.get("conn") is conn

    @pytest.mark.asyncio
    async def test_variant_kind_delegates_to_variant_path(self, monkeypatch):
        ctx = make_context()
        import mentor_variant_tools

        spy = AsyncMock(return_value='{"training_started": "warrior_cleaving_blow_drathian"}')
        monkeypatch.setattr(mentor_variant_tools, "_learn_variant_impl", spy)
        result = await _learn_impl(ctx, "variant", "warrior_cleaving_blow_drathian", "")
        assert json.loads(result)["training_started"] == "warrior_cleaving_blow_drathian"
        spy.assert_awaited_once_with(ctx, "warrior_cleaving_blow_drathian", "")

    @pytest.mark.asyncio
    async def test_unknown_kind_raises(self):
        ctx = make_context()
        # "spell"/"variant" are valid kinds now; use a genuinely unknown kind.
        with pytest.raises(ToolError, match="kind"):
            await _learn_impl(ctx, "potion", "healing", "")


class TestQueryRecipeRequirements:
    @pytest.mark.asyncio
    async def test_returns_requirement_set(self):
        ctx = make_context()
        result = json.loads(await _query_recipe_requirements_impl(ctx, "iron_sword", recipes_mod=_recipes()))
        assert result["materials"] == RECIPE["materials"]
        assert result["workspace_required"] == "forge"
        assert result["crafting_dc"] == 13
        assert result["time"] == "4 hours"
        assert result["tier"] == "trained"

    @pytest.mark.asyncio
    async def test_unknown_recipe_raises(self):
        ctx = make_context()
        with pytest.raises(ToolError, match="recipe"):
            await _query_recipe_requirements_impl(ctx, "mithril_blade", recipes_mod=_recipes(recipe=None))
