"""repair_item agent tool — NPC-blacksmith item repair (story-004, M5.4).

The deterministic price (rarity sp via durability.calculate_repair_cost, adjusted by
the blacksmith's disposition via workspace.compute_rental_price) is identical to the
REST quote (apps/server/src/repair.ts) so the voice charge == the client quote — no
Python/REST asymmetry (cf. risk b335bb95acbd). This tool is the *execution* surface:
it gates on the player's Crafting skill tier vs the item's durability-repair tier
(durability.repair_skill_tier), restores current_hits to the tier max, and debits gold.

Errors raise LiveKit ToolError (ADR 0002). The `_*_impl` helper exposes `*_mod=` keyword
seams for TEST-ONLY injection (mirrors crafting_tools). Registered in BLACKSMITH_TOOLS,
reached via the enter_mode(mode="blacksmith") handoff from a region agent (story-009;
M5 fold). The
pricing values come from the DB-loaded SSOT (pricing_queries) shared with the REST quote.
"""

import json
import logging

from livekit.agents.llm import ToolError, function_tool
from livekit.agents.voice import RunContext

import db
import db_content_queries
import db_mutations_inventory
import db_queries
import durability
import event_types as E
import pricing_queries
import rules_engine
import workspace
from action_sound_content import ACTION_SOUND_EXPORTS, publish_action_sound
from combat_events import isolated_publish
from db_mutations_inventory import InsufficientGold
from disposition import resolve_disposition
from game_events import publish_game_event
from rules_engine import SKILL_TIER_ORDER, SkillTier
from session_data import SessionData
from tool_preconditions import require_npc_present
from tool_support import _validate_id

logger = logging.getLogger("divineruin.tools")


def _can_repair_tier(player_tier: SkillTier, required_tier: SkillTier) -> bool:
    """True if the player's Crafting tier meets or exceeds the tier required to
    repair the item (Fragile->Untrained ... Masterwork->Master). Mirrors the
    SKILL_TIER_ORDER rank comparison used elsewhere (check_resolution._TIER_RANK)."""
    return SKILL_TIER_ORDER.index(player_tier) >= SKILL_TIER_ORDER.index(required_tier)


@function_tool()
async def repair_item(context: RunContext[SessionData], item_id: str, npc_id: str) -> str:
    """Repair a damaged item the player carries at an NPC blacksmith. The blacksmith
    refuses below Neutral disposition (Friendly 80% / Trusted 60% discount); the
    player must have a high enough Crafting skill for the item's durability tier and
    enough gold. On success the item is fully restored and the gold is debited.

    Args:
        item_id: The inventory item to repair.
        npc_id: The blacksmith NPC performing the repair.
    """
    return await _repair_item_impl(context, item_id, npc_id)


async def _repair_item_impl(
    context: RunContext[SessionData],
    item_id: str,
    npc_id: str,
    *,
    db_mod=db,
    queries_mod=db_queries,
    inv_mutations_mod=db_mutations_inventory,
    content_mod=db_content_queries,
    durability_mod=durability,
    workspace_mod=workspace,
    pricing_mod=pricing_queries,
) -> str:
    context.disallow_interruptions()
    _validate_id(item_id, "item_id")
    _validate_id(npc_id, "npc_id")
    player_id = context.userdata.acting_player_id
    location_id = context.userdata.location_id

    # Co-location gate: NPC-transaction tools must assert the NPC is present before
    # pricing/debiting — disposition alone can't gate an absent smith. Intentionally
    # pre-transaction (presence is schedule-derived, no writable row to lock, so it
    # doesn't belong inside the FOR-UPDATE block below).
    await require_npc_present(location_id, npc_id, queries=queries_mod, suffix=" to repair your gear")

    async with db_mod.transaction() as conn:
        player = await queries_mod.get_player(player_id, conn=conn, for_update=True)
        if not player:
            raise ToolError(f"Unknown player: {player_id}")

        stacks = await queries_mod.consumable_stacks(player_id, item_id, conn=conn, for_update=True)
        if not stacks:
            raise ToolError(f"You aren't carrying '{item_id}' to repair.")
        item = await content_mod.get_item(item_id, conn=conn)
        if item is None:
            material = await content_mod.get_material_definition(item_id, conn=conn)
            if material is None:
                raise ValueError(f"Inventory id {item_id!r} has no item or material catalog entry")
            raise ToolError(f"{material.get('name', item_id)} is a material and cannot be repaired.")
        name = item.get("name", item_id)
        if item.get("type") == "material":
            raise ToolError(f"{name} is a material and cannot be repaired.")
        durability_tier = item.get("durability_tier")
        if not durability_tier:
            raise ToolError(f"{name} has no durability and cannot be repaired.")
        # Surface a malformed tier as a ToolError (ADR 0002), not the bare ValueError
        # max_hits/repair_skill_tier would raise. Both key the same closed tier table.
        if durability_tier not in durability_mod.DURABILITY_MAX_HITS:
            raise ToolError(f"{name} has an unrepairable durability tier '{durability_tier}'.")
        max_h = durability_mod.max_hits(durability_tier)

        def hits(stack: dict) -> int:
            current = stack.get("current_hits")
            return max_h if current is None else current  # never-damaged reads as full (story-003 lazy default)

        # Clean and stolen stacks of one item wear separately: repair the worn damaged one, else the
        # first damaged in clean-first order.
        damaged = [(stolen_from, stack) for stolen_from, stack in stacks if hits(stack) < max_h]
        if not damaged:
            raise ToolError(f"{name} is not damaged.")
        mark, _ = next((entry for entry in damaged if entry[1].get("equipped")), damaged[0])

        # disposition gate (refuse below Neutral) + price
        disposition = await resolve_disposition(
            npc_id, player_id, conn=conn, queries_mod=queries_mod, content_mod=content_mod
        )
        pricing = await pricing_mod.get_economy_pricing()
        try:
            base_sp = durability_mod.calculate_repair_cost(
                item.get("rarity", "common"), cost_table=pricing["repair_cost_sp"]
            )
            quote = workspace_mod.compute_rental_price(
                base_sp, disposition, multipliers=pricing["disposition_multipliers"]
            )
        except ValueError as exc:
            raise ToolError(f"Cannot price the repair of {name}: {exc}") from exc
        if not quote.available:
            raise ToolError(quote.reason)

        # skill-tier gate (player Crafting tier >= the item's repair tier)
        crafting_tier = rules_engine._get_skill_tier(player, "crafting")
        required_tier = durability_mod.repair_skill_tier(durability_tier)
        if not _can_repair_tier(crafting_tier, required_tier):
            raise ToolError(f"Repairing {name} needs Crafting {required_tier}; you are {crafting_tier}.")

        price_gp = quote.price_sp / pricing["silver_per_gold"]
        await inv_mutations_mod.update_item_durability(player_id, item_id, max_h, stolen_from=mark, conn=conn)
        context.userdata.validate_acting_player(player_id)
        try:
            currency = await inv_mutations_mod.debit_player_gold(player_id, price_gp, source="repair", conn=conn)
        except InsufficientGold as exc:
            gold = player.get("gold", 0)
            raise ToolError(f"Not enough gold: repairing {name} costs {price_gp:.1f}gp and you have {gold}gp.") from exc

    with isolated_publish("repair balance"):
        await publish_game_event(
            context.userdata.room,
            E.CURRENCY_SPENT,
            currency,
            event_bus=context.userdata.event_bus,
        )
    logger.info("repair_item: player=%s npc=%s item=%s restored_to=%d", player_id, npc_id, item_id, max_h)
    await publish_action_sound(context.userdata, ACTION_SOUND_EXPORTS["ACTION_REPAIR_ITEM"])
    return json.dumps({"item_id": item_id, "stolen_from": mark, "restored_to": max_h, "price_sp": quote.price_sp})
