"""Resolve crafting with catalog quality tables, then offer sale for a priced output."""

import random
from dataclasses import asdict

import thyra_seasons
from async_rules import resolve_crafting
from check_skill_modifier import CRAFTING_ACTIVITY_SKILL
from db_content_queries import get_item
from pricing_queries import get_economy_pricing
from quality_outcomes import get_quality_outcomes
from recipes import get_recipe, require_crafting_npc
from sale_pricing import quote_sale


async def resolve_crafting_outcome(activity: dict, player_data: dict, *, rng: random.Random | None = None) -> dict:
    """Resolve a crafting activity to an outcome dict, with quality tables threaded in.

    A queued row with a valid narrator can resolve without a recipe or quality table.
    Older rows without a narrator need the seeded recipe to supply one.
    """
    parameters = activity.get("parameters", {})
    recipe_id = parameters.get("recipe_id", "")
    recipe = await get_recipe(recipe_id)
    if "npc_id" in parameters:
        npc_id = parameters["npc_id"]
    else:
        npc_id = recipe["crafting_npc_id"] if recipe is not None else None
    await require_crafting_npc(npc_id, f"Crafting activity {activity.get('id')} (recipe {recipe_id!r})")
    quality_tables = await get_quality_outcomes(recipe["category"]) if recipe else None
    outcome = resolve_crafting(
        player_data,
        parameters,
        workspace_access=parameters.get("workspace_access"),
        crafting_tier=parameters.get("crafting_tier"),
        quality_tables=quality_tables,
        season=await thyra_seasons.skill_season(player_data, CRAFTING_ACTIVITY_SKILL),
        rng=rng,
    )
    result = asdict(outcome)
    result["narrative_context"]["npc_id"] = npc_id
    if outcome.tier == "success":
        item = await get_item(result["crafted_item_id"])
        if item is None:
            raise ValueError(f"Crafted item {result['crafted_item_id']} is missing")
        pricing = await get_economy_pricing()
        quote = quote_sale(item, pricing, kind="crafted")
        if quote["available"]:
            price_sp = quote["price_sp"]
            result.update(price_sp=price_sp, gold=price_sp / pricing["silver_per_gold"])
        else:
            result["decision_options"] = [option for option in result["decision_options"] if option["id"] != "sell"]
    # Thread the recipe's per-band sensory cue into the narration context (decision
    # crafting-narration-ssot): narration_cues[band] is the base prose for the resolved
    # band, complementary to the per-category bonus/flaw. None-tolerant — a recipe may
    # omit exceptional/partial cues (success/failure are always present).
    if recipe:
        cue = (recipe.get("narration_cues") or {}).get(result["tier"])
        if cue:
            result["narrative_context"]["recipe_cue"] = cue
    return result
