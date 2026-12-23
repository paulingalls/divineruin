"""Experimentation agent tool (story-004, M5.3).

As of M26 (story-003) this is the ``_experiment_with_materials_impl`` helper, no longer
a registered ``@function_tool``: it is reached via ``begin_activity(kind="experiment")``.

`experiment_with_materials` lets the player craft WITHOUT a known recipe: they commit a
material set toward an intended output, and a crafting check at the recipe's normal DC +4
decides success. It resolves IMMEDIATELY (decision experimentation-immediate) — unlike
start_crafting_project's async wait-window — because it's the interactive "I try mixing
these" moment. Mutating-tool conventions mirror recipe_tools/crafting_tools: FOR-UPDATE
player lock, materials spent via the shared allocate→consume chain, ToolError (ADR 0002).

Outcomes:
- match + roll success → produce the item AND learn the recipe (learned_via=experimentation).
- match + roll failure → materials spent, nothing learned; RETRYABLE (not recorded).
- no match (no recipe makes the output from these materials) → materials spent, the combo
  recorded in player_failed_experiments so it isn't fruitlessly retried (short-circuits
  next time WITHOUT consuming). Decision experimentation-dedup-no-match-only.
"""

import json
import logging

from livekit.agents.llm import ToolError
from livekit.agents.voice import RunContext

import check_skill
import db
import db_crafting_queries
import db_mutations
import db_queries
import experimentation
import experimentation_db
import materials as materials_module
import recipe_validation
import recipes
from check_skill_modifier import CRAFTING_ACTIVITY_SKILL
from content_retirement import is_retired
from inventory_refresh import publish_inventory
from session_data import SessionData
from tool_support import _validate_id

logger = logging.getLogger("divineruin.experimentation_tools")


async def _experiment_with_materials_impl(
    context: RunContext[SessionData],
    materials: dict[str, int],
    intended_output: str,
    *,
    db_mod=db,
    queries_mod=db_queries,
    crafting_queries_mod=db_crafting_queries,
    mutations_mod=db_mutations,
    recipes_mod=recipes,
    materials_mod=materials_module,
    validation_mod=recipe_validation,
    exp_db_mod=experimentation_db,
    rng=None,
) -> str:
    context.disallow_interruptions()
    _validate_id(intended_output, "intended_output")
    if not materials or not all(isinstance(q, int) and not isinstance(q, bool) and q > 0 for q in materials.values()):
        raise ToolError("Provide a non-empty map of material_id -> positive quantity.")
    # Material ids are player/LLM-supplied and flow into consume + the dedup record on the
    # no-match path, so validate them like intended_output (sibling tools only ever consume
    # recipe-sourced ids; this is the one untrusted-id surface).
    for mid in materials:
        _validate_id(mid, "material_id")
    player_id = context.userdata.acting_player_id
    logger.info("experiment_with_materials: player=%s output=%s", player_id, intended_output)

    # Cached reference reads BEFORE the txn (pool-exhaustion guard, like _learn_recipe_impl).
    all_recipes = await recipes_mod.list_recipes()
    catalog = await materials_mod.get_materials_catalog()
    combo_key = experimentation.make_combination_key(materials)

    async with db_mod.transaction() as conn:
        player = await queries_mod.get_player(player_id, conn=conn, for_update=True)
        if not player:
            raise ToolError(f"Unknown player: {player_id}")
        known = frozenset(await crafting_queries_mod.get_player_known_recipe_ids(player_id, conn=conn))

        # Prefer an UNKNOWN recipe the player can legitimately discover (so a known recipe
        # sharing the output doesn't shadow a distinct unknown one).
        match = experimentation.find_matching_recipe(
            [recipe for recipe in all_recipes if not is_retired(recipe)],
            intended_output,
            materials,
            catalog,
            exclude_ids=known,
        )

        available = await crafting_queries_mod.get_player_materials(
            player_id, conn=conn, for_update=True, allow_tainted=bool(match and match["tainted_materials"])
        )

        if match is None and any(r["output_item"] == intended_output and r["id"] in known for r in all_recipes):
            # No unknown recipe is experimentable, but the player ALREADY KNOWS a recipe for
            # this output (whether or not the offered materials satisfy it) — that's "craft it
            # with the right materials", never a fruitless experiment. Don't consume or record.
            raise ToolError(f"You already know how to make {intended_output}; just craft it with the right materials.")

        if match is None:
            retired = experimentation.find_matching_recipe(
                [recipe for recipe in all_recipes if is_retired(recipe)],
                intended_output,
                materials,
                catalog,
                exclude_ids=known,
            )
            if retired is not None:
                raise ToolError(f"Recipe {retired['id']} is retired and cannot be discovered.")

        if match is not None:
            alloc = validation_mod.allocate_materials(match["materials"], available, catalog)
            if not alloc.satisfied:
                stolen = await crafting_queries_mod.get_player_materials(
                    player_id, conn=conn, stolen_only=True, allow_tainted=match["tainted_materials"]
                )
                reason = alloc.reason
                if validation_mod.has_eligible_material(match["materials"], stolen, catalog):
                    reason += ". Stolen materials cannot be used for experimentation."
                raise ToolError(f"You can't spare the materials for that: {reason}")
            context.userdata.validate_acting_player(player_id)
            await mutations_mod.consume_player_materials(
                player_id, alloc.by_id, allow_tainted=match["tainted_materials"], conn=conn
            )
            session = context.userdata
            outcome = experimentation.resolve_experimentation(
                player,
                match["crafting_dc"],
                ally_present=session.allies_present_for(player_id),
                **await check_skill.skill_context(
                    session, player, CRAFTING_ACTIVITY_SKILL, player_id=player_id, conn=conn
                ),
                rng=rng,
            )
            roll_details: dict[str, object] = {
                "roll": outcome.roll,
                "dc": outcome.dc,
                "total": outcome.total,
                "margin": outcome.margin,
            }
            if outcome.crafting_synergy is not None:
                roll_details["crafting_synergy"] = outcome.crafting_synergy
            if outcome.success:
                context.userdata.validate_acting_player(player_id)
                await mutations_mod.add_player_known_recipe(player_id, match["id"], "experimentation", conn=conn)
                result = json.dumps(
                    {
                        "outcome": "success",
                        "learned_recipe": match["id"],
                        "produced_item": match["output_item"],
                        **roll_details,
                    }
                )
            else:
                result = json.dumps(
                    {
                        "outcome": "failure",
                        "learned_recipe": None,
                        "retryable": True,
                        **roll_details,
                    }
                )
        else:
            # No recipe makes intended_output from these materials.
            if await exp_db_mod.has_failed_experiment(player_id, intended_output, combo_key, conn=conn):
                return json.dumps({"outcome": "already_tried", "learned_recipe": None, "consumed": False})
            short = {mid: qty for mid, qty in materials.items() if available.get(mid, 0) < qty}
            if short:
                stolen = await crafting_queries_mod.get_player_materials(player_id, conn=conn, stolen_only=True)
                if any(stolen.get(mid, 0) > 0 for mid in short):
                    raise ToolError("Stolen materials cannot be used for experimentation.")
                raise ToolError("You don't have the materials you described.")
            await mutations_mod.consume_player_materials(player_id, materials, conn=conn)
            context.userdata.validate_acting_player(player_id)
            await exp_db_mod.record_failed_experiment(player_id, intended_output, combo_key, conn=conn)
            result = json.dumps({"outcome": "no_match", "learned_recipe": None, "consumed": True})

    await publish_inventory(context.userdata, player_id, queries=queries_mod)
    return result
