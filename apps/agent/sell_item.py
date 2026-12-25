from typing import Annotated

from livekit.agents.llm import ToolError, function_tool
from livekit.agents.voice import RunContext
from pydantic import Field

import check_resolution
import condition_voice_rules
import db_content_queries
import db_mutations_inventory
import db_mutations_merchant
import db_mutations_reputation
import db_queries
import event_types as E
import sale_pricing
from action_sound_content import ACTION_SOUND_EXPORTS, publish_action_sound
from check_skill import skill_context
from combat_state import CombatState
from condition_consume import consume_beneficial_conditions, serialize_combat_check
from consignment import OFFER_PREFIX, expires_on, place
from db_errors import db_tool, validated_player_conditions
from dice_roll_payloads import build_skill_dice_roll_payload
from disposition import resolve_disposition
from durability import max_hits
from game_events import publish_game_event
from inventory_selection import parse_stack_selector
from market_prices import market_field
from merchant_purse import bind_sale_option, sale_terms
from merchant_tools import MerchantVisit, merchant_visit, receipt
from session_data import SessionData
from workspace import whole_silver

_REFUSAL = {
    "hostile": "This merchant is hostile and refuses to trade.",
    "quest_item": "Merchants won't buy quest items.",
    "wrong_type": "This merchant doesn't buy that type of item.",
    "wrong_rarity": "This merchant doesn't buy items of that rarity.",
    "no_value_base": "This item has no sale value.",
    "priced_to_zero": "This item is worth less than a silver.",
}


async def _resolve_fence_detection(
    session: SessionData,
    visit: MerchantVisit,
    player: dict,
    faction_id: str,
    npc_id: str,
    item_id: str,
) -> tuple[check_resolution.SkillCheckResult, dict, CombatState | None]:
    player_id, conn = visit.player_id, visit.conn
    validated_player_conditions(player, player_id)
    result = check_resolution.resolve_skill_check_dc(
        condition_voice_rules.roll_data(player, session.combat_state, player_id),
        "deception",
        12,
        ally_present=session.allies_present_for(player_id),
        hearing_only=False,
        player_id=player_id,
        in_combat=session.combat_state is not None,
        **await skill_context(session, player, "deception", player_id=player_id, conn=conn),
    )
    consumed_state = await consume_beneficial_conditions(
        player_id, result.consumed_conditions, conn=conn, combat_state=session.combat_state
    )
    reputation_change = 0
    reputation = {}
    narrative_hint = "The sale went unnoticed."
    if not result.success:
        reputation_change = -3
        reputation["reputation"] = await db_mutations_reputation.adjust_player_faction_reputation(
            player_id,
            faction_id,
            reputation_change,
            f"Detected fence sale of {item_id} at {npc_id} ({faction_id})",
            conn=conn,
        )
        narrative_hint = "The faction caught wind of the sale. You lost 3 reputation with them."

    details = {
        "dc": result.dc,
        "player_id": player_id,
        "npc_id": npc_id,
        "item_id": item_id,
        "faction_id": faction_id,
        "detected": not result.success,
        "reputation_change": reputation_change,
        "narrative_hint": narrative_hint,
        **reputation,
        **({"gift_name": result.gift_name} if result.gift_name else {}),
        **({"context_synergy": result.context_synergy} if result.context_synergy is not None else {}),
    }
    return result, details, consumed_state


@function_tool()
@db_tool
@serialize_combat_check
async def sell_item(
    context: RunContext[SessionData],
    item_id: str,
    npc_id: str,
    quantity: Annotated[int, Field(strict=True)],
    offer_id: str = "",
) -> str:
    """Sell carried goods to a present merchant. Read offers aloud and wait for consent.
    Say what sold and how much silver was paid only for a completed sale.
    If the receipt includes detection, voice the Deception result and any faction reputation loss.

    Args:
        item_id: The transact_item_id from query_info (inventory). Fences buy stolen stacks and ordinary merchants buy
            clean stacks. Equipped, tainted and quest items cannot be sold.
        npc_id: The merchant ID from the present NPCs shared at trade entry.
        quantity: How many units the player agrees to sell. Must be at least one.
        offer_id: Empty for a new sale request. After consent, use the ID of the offered option.
    """
    session = context.userdata
    detection = None
    consumed_state = None
    async with merchant_visit(context, npc_id) as visit:
        item_id, tainted, stolen_from = parse_stack_selector(item_id)
        if quantity < 1:
            raise ToolError("Sell at least one item.")
        conn = visit.conn
        player_id = visit.player_id
        merchant = visit.merchant
        item = await db_content_queries.get_item(item_id, conn=conn)
        if item is None:
            raise ToolError(f"'{item_id}' has no catalog sale value.")

        fence = visit.npc["role_archetype"] == "fence"
        if tainted:
            raise ToolError(f"Merchants won't buy tainted {item['name']}.")
        if fence and stolen_from is None:
            raise ToolError(f"{visit.npc['name']} only buys stolen goods.")
        if not fence and stolen_from is not None:
            raise ToolError(f"Take stolen {item['name']} to a fence.")

        stack = await db_queries.get_inventory_item(
            player_id, item_id, conn=conn, for_update=True, stolen_from=stolen_from
        )
        if stack is None:
            if fence:
                raise ToolError(f"You aren't carrying that stolen stack of {item['name']}.")
            if await db_queries.get_inventory_item(player_id, item_id, conn=conn, tainted=True) is not None:
                raise ToolError(f"Merchants won't buy tainted {item['name']}.")
            if any(
                held["id"] == item_id and held["stolen_from"] is not None
                for held in await db_queries.get_player_inventory(player_id, conn=conn)
            ):
                raise ToolError(f"Take stolen {item['name']} to a fence.")
            raise ToolError(f"You aren't carrying {item['name']}.")
        if quantity > stack["quantity"]:
            raise ToolError(f"You only carry {stack['quantity']} available to sell.")
        if stack.get("equipped", False):
            raise ToolError(f"{item['name']} is equipped. Unequip it before selling.")

        disposition = await resolve_disposition(
            npc_id, player_id, conn=conn, default_disposition=visit.npc.get("default_disposition", "neutral")
        )
        market = visit.market_for(item.get("economic_tags", ()))
        quote = sale_pricing.quote_sale(
            item,
            visit.pricing,
            kind="merchant",
            disposition=disposition,
            pool=visit.pool,
            pools=visit.pools,
            market_multiplier=market.multiplier,
            has_surplus=market.has_surplus,
        )
        player = None
        if fence:
            player = await db_queries.get_player(player_id, conn=conn)
            if player is None:
                raise ToolError("Unknown character.")
            quote = sale_pricing.fence_quote(quote, player)
        if not quote["available"]:
            reason = _REFUSAL[quote["reason"]]
            if buyer := quote["merchant_kind"]:
                reason += f" Try a {buyer}."
            raise ToolError(reason)

        unit_sp = quote["price_sp"]
        clause = quote.get("synergy_clause_id")
        bonus_receipt = {"synergy_clause_id": clause} if clause is not None else {}
        traveling = visit.slot is not None
        if traveling:
            unit_sp = whole_silver(unit_sp, 0.9)
        terms, refusal = sale_terms(
            merchant.state,
            item,
            item_id,
            quantity,
            unit_sp,
            disposition,
            allow_consignment=not (fence or traveling),
        )
        if any(kind == "consignment" for kind, _ in terms):
            hits = stack.get("current_hits")
            tier = item.get("durability_tier")
            if tier and hits is not None and hits < max_hits(tier):
                terms = [(kind, total) for kind, total in terms if kind != "consignment"]
                refusal = {"reason": f"{item['name']} is damaged. Please get it mended first."}
        if offer_id.startswith(OFFER_PREFIX) and not any(kind == "consignment" for kind, _ in terms):
            reason = (
                "Traveling merchants do not take consignments."
                if traveling
                else refusal.get("reason", "That item is no longer eligible for consignment.")
            )
            raise ToolError(reason)
        if not terms:
            return receipt(visit, {"status": "refused", **refusal})

        if not fence and not offer_id and terms[0][0] == "full":
            total_sp = terms[0][1]
        else:
            quote_state = (npc_id, player_id, item_id, merchant.today, unit_sp, merchant.revision)
            if fence:
                quote_state = (*quote_state, stolen_from)
            options = [bind_sale_option(kind, total, quantity, quote_state) for kind, total in terms]
            chosen = next((option for option in options if option["offer_id"] == offer_id), None)
            if chosen is None:
                response = {
                    "status": "offer",
                    "item_id": item_id,
                    "npc_id": npc_id,
                    "quantity": quantity,
                    "quoted_total_price_sp": unit_sp * quantity,
                    "options": options,
                    **bonus_receipt,
                    **market_field(market.narration(surplus_only=True)),
                }
                if offer_id:
                    response["reason"] = "That offer has changed. Ask about the current offer."
                elif refusal:
                    response.update(refusal)
                return receipt(visit, response)
            total_sp = chosen["total_price_sp"]
            if chosen["kind"] == "consignment":
                # The visit holds the merchant write lock while checking the current release.
                retired = await conn.fetchval("SELECT data ? 'retired' FROM public.npcs WHERE id = $1", npc_id)
                if retired:
                    raise ToolError(f"Merchant {npc_id} is retired and cannot take consignments.")
                entry = place(player_id, item_id, quantity, total_sp, merchant.today)
                merchant.state["consigned_items"].append(entry)
                await db_mutations_merchant.record_sale(npc_id, merchant.state, item_id, quantity, 0, conn=conn)
                await db_mutations_inventory.transact_inventory(player_id, item_id, -quantity, conn=conn)
                merchant.inventory_owners.add(player_id)
                return receipt(
                    visit,
                    {
                        "status": "consigned",
                        "npc_id": npc_id,
                        **entry,
                        "days_until_sale": entry["sale_day"] - merchant.today,
                        "expiry_day": expires_on(entry),
                    },
                )

        await db_mutations_merchant.record_sale(npc_id, merchant.state, item_id, quantity, total_sp, conn=conn)
        await db_mutations_inventory.transact_inventory(
            player_id, item_id, -quantity, conn=conn, stolen_from=stolen_from
        )
        merchant.inventory_owners.add(player_id)
        await visit.credit(total_sp / visit.pricing["silver_per_gold"], "sale")
        if stolen_from:
            assert player is not None, "Faction-marked goods require a fence with a locked seller"
            result, details, consumed_state = await _resolve_fence_detection(
                session, visit, player, stolen_from, npc_id, item_id
            )
            detection = build_skill_dice_roll_payload(
                result,
                roll_type="fence_detection",
                success=result.success,
                dramatic=result.dramatic,
                context=result.context,
                **details,
            )
        response = receipt(
            visit,
            {
                "status": "sold",
                "item_id": item_id,
                "npc_id": npc_id,
                "quantity": quantity,
                "unit_price_sp": total_sp // quantity if total_sp % quantity == 0 else None,
                "total_price_sp": total_sp,
                **bonus_receipt,
                **market_field(market.narration(surplus_only=True)),
                **({"detection": detection} if detection is not None else {}),
            },
        )

    if consumed_state is not None:
        session.combat_state = consumed_state
    if detection is not None:
        await publish_game_event(session.room, E.DICE_ROLL, detection, event_bus=session.event_bus)
    await publish_action_sound(session, ACTION_SOUND_EXPORTS["ACTION_SELL_ITEM"])
    return response
