"""Recipe acquisition agent tools (story-006, M5.1; learn verb M5 story-002).

`learn(kind, id, source)` is the generic acquire-knowledge verb (ADR 0007).
The recipe kind dispatches to `_learn_recipe_impl` — the mutating
write surface that locks the player row FOR UPDATE (serializing per-player learns
so the slot count→write is atomic), gates on recipe-slot capacity
(recipe_validation), and records the learn in player_known_recipes. An unknown kind
fails loud with ToolError. Recipe requirements are read via `query_info` (M26
Phase-5 fold, story-002).

Errors raise LiveKit `ToolError` (ADR 0002). The `_*_impl` helpers expose
`*_mod=` keyword seams for TEST-ONLY injection; production callers use the
`@function_tool` wrappers. Recipe data comes from the DB-loaded recipes accessor
(story-005); slot caps from recipe_validation (mirrors migration 019).
"""

import json
import logging

from livekit.agents.llm import ToolError, function_tool
from livekit.agents.voice import RunContext

import db
import db_crafting_queries
import db_mutations
import db_queries
import mentor_variant_tools
import recipe_slots
import recipes
import rules_engine
import spell_tools
from action_sound_content import ACTION_SOUND_EXPORTS, publish_action_sound
from content_retirement import is_retired
from recipe_validation import validate_recipe_slot_capacity
from session_data import SessionData
from tool_support import _validate_id

logger = logging.getLogger("divineruin.recipe_tools")

# player_known_recipes.learned_via acquisition tracks (migration 019 / spec §Recipe Acquisition).
LEARNED_VIA = frozenset({"training", "npc_teaching", "discovery", "experimentation", "tier_advancement"})


@function_tool()
async def learn(
    context: RunContext[SessionData],
    kind: str,
    id: str,
    source: str = "",
) -> str:
    """Record that the player has gained permanent knowledge. Use when an NPC
    teaches a recipe or spell, the player finds a schematic or scroll, or
    otherwise acquires one.

    Args:
        kind: What is being learned — "recipe", "spell", or "variant".
        id: The thing learned — a recipe id, spell id, or mentor-variant id.
        source: HOW it was acquired. Recipe: training, npc_teaching, discovery,
            experimentation, tier_advancement. Spell: discovery (scroll) or
            npc_teaching (mentor). Variant: omit — a mentor variant is acquired by
            training with its mentor over a multi-session loop (this BEGINS that
            training; the variant unlocks after the cycles complete).
    """
    return await _learn_impl(context, kind, id, source)


async def _learn_impl(
    context: RunContext[SessionData],
    kind: str,
    id: str,
    source: str = "",
    *,
    db_mod=db,
    queries_mod=db_queries,
    crafting_queries_mod=db_crafting_queries,
    mutations_mod=db_mutations,
    recipes_mod=recipes,
    slots_mod=recipe_slots,
) -> str:
    # Each kind owns its own source validation (recipe gates source against
    # LEARNED_VIA inside _learn_recipe_impl). A new kind MUST validate source
    # itself — the optional source="" at this seam is not a free pass.
    if kind == "recipe":
        return await _learn_recipe_impl(
            context,
            id,
            source,
            db_mod=db_mod,
            queries_mod=queries_mod,
            crafting_queries_mod=crafting_queries_mod,
            mutations_mod=mutations_mod,
            recipes_mod=recipes_mod,
            slots_mod=slots_mod,
        )
    if kind == "spell":
        # Spell-domain impl (ADR 0007): no new tool, just a new kind. spell_tools
        # validates the source ({discovery, npc_teaching}), the archetype's magic source
        # and the level→tier gate.
        result = await spell_tools._learn_spell_impl(context, id, source)
        await publish_action_sound(context.userdata, ACTION_SOUND_EXPORTS["ACTION_LEARN_SPELL"])
        return result
    if kind == "variant":
        # Mentor-variant impl (ADR 0007, M9): unlike recipe/spell this INITIATES a
        # multi-session training loop rather than acquiring instantly. mentor_variant_tools
        # validates the variant + co-location and starts the cycle.
        return await mentor_variant_tools._learn_variant_impl(context, id, source)
    raise ToolError(f"Unknown kind {kind!r}; expected one of: recipe, spell, variant.")


async def _learn_recipe_impl(
    context: RunContext[SessionData],
    recipe_id: str,
    learned_via: str,
    *,
    db_mod=db,
    queries_mod=db_queries,
    crafting_queries_mod=db_crafting_queries,
    mutations_mod=db_mutations,
    recipes_mod=recipes,
    slots_mod=recipe_slots,
) -> str:
    context.disallow_interruptions()
    _validate_id(recipe_id, "recipe_id")
    if learned_via not in LEARNED_VIA:
        raise ToolError(f"Invalid learned_via {learned_via!r}; expected one of {sorted(LEARNED_VIA)}.")
    player_id = context.userdata.acting_player_id
    logger.info("learn recipe: player=%s recipe=%s via=%s", player_id, recipe_id, learned_via)

    # Cached reference reads — done BEFORE opening the txn so they don't acquire a
    # second pooled connection while this learn holds one (pool max_size=5; a
    # nested acquire under cold-cache concurrency could exhaust the pool).
    recipe = await recipes_mod.get_recipe(recipe_id)
    if recipe is None:
        raise ToolError(f"Unknown recipe: {recipe_id}")
    if is_retired(recipe):
        raise ToolError(f"Recipe {recipe_id} is retired and cannot be learned.")
    slots = await slots_mod.get_recipe_slots()

    async with db_mod.transaction() as conn:
        # Lock the player row so a concurrent learn can't pass the same slot
        # check before this one's write lands (count→insert stays atomic).
        player = await queries_mod.get_player(player_id, conn=conn, for_update=True)
        if not player:
            raise ToolError(f"Unknown player: {player_id}")

        crafting_tier = rules_engine._get_skill_tier(player, "crafting")
        known_count = await crafting_queries_mod.count_player_known_recipes(player_id, conn=conn)

        # A missing/partial recipe_slots row for a real crafting tier is a content
        # bug; surface it as ToolError so the tool keeps its ADR-0002 error shape
        # instead of leaking a raw ValueError/KeyError to the agent.
        try:
            capacity = validate_recipe_slot_capacity(crafting_tier, known_count, recipe["tier"], slots)
        except (ValueError, KeyError) as exc:
            raise ToolError(f"Recipe slot configuration error for crafting tier {crafting_tier!r}: {exc}") from exc
        if not capacity.allowed:
            raise ToolError(capacity.reason)

        context.userdata.validate_acting_player(player_id)
        inserted = await mutations_mod.add_player_known_recipe(player_id, recipe_id, learned_via, conn=conn)
        if not inserted:
            raise ToolError(f"Player already knows recipe {recipe_id}.")

    await publish_action_sound(context.userdata, ACTION_SOUND_EXPORTS["ACTION_LEARN_RECIPE"])
    return json.dumps(
        {
            "learned": recipe_id,
            "name": recipe["name"],
            "tier": recipe["tier"],
            "learned_via": learned_via,
            "known_count": known_count + 1,
        }
    )


async def _query_recipe_requirements_impl(
    context: RunContext[SessionData],
    recipe_id: str,
    *,
    recipes_mod=recipes,
) -> str:
    _validate_id(recipe_id, "recipe_id")
    recipe = await recipes_mod.get_recipe(recipe_id)
    if recipe is None:
        raise ToolError(f"Unknown recipe: {recipe_id}")
    return json.dumps(
        {
            "recipe_id": recipe["id"],
            "name": recipe["name"],
            "tier": recipe["tier"],
            "materials": recipe["materials"],
            "optional_materials": recipe["optional_materials"],
            "workspace_required": recipe["workspace_required"],
            "crafting_dc": recipe["crafting_dc"],
            "time": recipe["time"],
        }
    )
