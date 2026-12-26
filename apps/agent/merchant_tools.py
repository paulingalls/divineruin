import json
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

import asyncpg
from livekit.agents import Agent
from livekit.agents.llm import ChatContext, ToolError, function_tool
from livekit.agents.voice import RunContext

import aethos_clock
import db
import db_content_queries
import db_mutations_inventory
import db_mutations_merchant
import db_queries
import db_quest_queries
import event_types as E
import inventory_pools
import play_events
import pricing_queries
import traveling_merchant
from aethos_clock import spoken_time
from catalog_parse import parse_dict, parse_str
from consignment import Consignment, expires_on, proceeds_sp
from content_retirement import is_retired
from db_errors import db_tool
from game_events import publish_game_event
from inventory_pools import InventoryPool
from inventory_refresh import inventory_payload
from market_phase import Occurrence
from market_prices import MarketPrice, market_field, match_market
from merchant_purse import require_visit_feature
from sale_pricing import economy_size, economy_traits, merchant_gold_allocation
from session_data import SessionData
from tool_preconditions import require_npc_present
from tool_support import _validate_id


@dataclass
class MerchantVisit:
    conn: asyncpg.Connection
    npc: dict
    pool: InventoryPool
    pools: dict[str, InventoryPool]
    pricing: dict
    traits: tuple[str, ...]
    merchant: db_mutations_merchant.LockedMerchant
    player_id: str
    market_events: tuple[Occurrence, ...]
    slot: traveling_merchant.Opening | None = None
    feature: tuple[traveling_merchant.FeatureItem, str] | None = None
    rumors: tuple[traveling_merchant.Rumor, ...] = ()
    currency: tuple[str, dict] | None = None

    def market_for(self, tags: Iterable[str]) -> MarketPrice:
        return match_market(tags, self.market_events, self.merchant.today)

    async def eligible_rumors(
        self, rumors: tuple[traveling_merchant.Rumor, ...]
    ) -> tuple[traveling_merchant.Rumor, ...]:
        if not rumors:
            return ()
        quests = await db_quest_queries.get_active_player_quests(self.player_id, conn=self.conn)
        return traveling_merchant.eligible_rumors(rumors, quests)

    async def credit(self, amount: Decimal | float, source: str) -> None:
        payload = await db_mutations_inventory.credit_player_gold(self.player_id, amount, source=source, conn=self.conn)
        self.currency = E.CURRENCY_GAINED, payload

    async def debit(self, amount: Decimal, source: str, *, purchase: dict) -> float:
        payload = await db_mutations_inventory.debit_player_gold(
            self.player_id, amount, source=source, conn=self.conn, purchase=purchase
        )
        self.currency = E.CURRENCY_SPENT, payload
        return payload["new_balance"]


def in_entry_trade_roster(agent: object, location_id: str, npc_id: str) -> bool:
    from merchant_agent import MerchantAgent

    return isinstance(agent, MerchantAgent) and agent.entry_location_id == location_id and npc_id in agent.entry_npc_ids


@asynccontextmanager
async def merchant_visit(
    context: RunContext[SessionData], npc_id: str, *, no_pool_verb: str = "buy"
) -> AsyncIterator[MerchantVisit]:
    _validate_id(npc_id, "npc_id")
    context.disallow_interruptions()
    session = context.userdata
    player_id = session.acting_player_id
    location_id = session.location_id
    npc = await db_content_queries.get_npc(npc_id)
    if npc is not None and is_retired(npc):
        raise ToolError(f"Merchant {npc_id} is retired and unavailable for trade.")
    itinerary = traveling_merchant.parse_itinerary(npc_id, npc) if npc is not None else None
    slot = None
    try:
        if itinerary is None:
            if not in_entry_trade_roster(context.session.current_agent, location_id, npc_id):
                await require_npc_present(location_id, npc_id, suffix=" to trade")
        else:
            instant = aethos_clock.now()
            slot = traveling_merchant.opening(npc_id, itinerary, instant)
            if not traveling_merchant.is_present(itinerary, slot, location_id, instant):
                raise _merchant_absent(npc_id, slot)

        async with db.transaction() as conn, play_events.bind(session.lifetime):
            if npc is None:
                raise ToolError(f"Unknown merchant: {npc_id}")
            pool_id = npc["inventory_pool"]
            if pool_id is None:
                raise ToolError(f"{npc['name']} doesn't {no_pool_verb} goods.")
            cart = None
            if itinerary is None:
                pools = await inventory_pools.get_inventory_pools(conn=conn)
            else:
                pools = await inventory_pools.get_inventory_pools(conn=conn, extra_pool=traveling_merchant.EXOTIC_POOL)
                assert slot is not None
                rotation = itinerary.feature_rotation
                feature = rotation[slot.ordinal % len(rotation)]
                cart = db_mutations_merchant.VisitCart(slot, pools[traveling_merchant.EXOTIC_POOL], feature)
            pool = pools[pool_id]
            pricing = await pricing_queries.get_economy_pricing(conn=conn)
            location = await db_content_queries.get_location(location_id, conn=conn)
            allocation = merchant_gold_allocation(pool, location, pricing, location_id=location_id)
            location_ctx = f"locations[{location_id}]"
            location_data = parse_dict(location, location_ctx)
            traits = economy_traits(location_data.get("personality"), location_ctx)
            merchant = await db_mutations_merchant.lock_merchant(
                npc_id,
                allocation,
                player_id,
                pool=pool,
                size=economy_size(location_data.get("settlement_tier"), location_ctx),
                traits=traits,
                pricing=pricing,
                conn=conn,
                cart=cart,
            )
            region = parse_str(location_data.get("region"), f"{location_ctx}.region")
            market_events = await db_queries.get_market_occurrences(region, conn=conn)
            stock_pool = pool
            visit_feature = None
            if cart is not None:
                saved = require_visit_feature(merchant.state)
                item_id = saved["item_id"]
                names = await conn.fetchrow(
                    """
                    SELECT live.data->>'name' AS live_name, items.data->>'name' AS pinned_name,
                           items.data ? 'retired' AS pinned_retired
                    FROM public.items AS live LEFT JOIN items USING (id) WHERE live.id = $1
                    """,
                    item_id,
                )
                if names is None:
                    raise ValueError(f"Untracked inventory item {item_id!r} for pool {pool['id']}")
                parse_str(names["live_name"], f"public.items[{item_id}].name")
                # The cart keeps its feature for the visit, including across a release.
                pinned_name = None if names["pinned_retired"] else names["pinned_name"]
                stock_pool = traveling_merchant.cart_pool(
                    pool, cart.exotics, saved if pinned_name is not None else None
                )
                if pinned_name is not None:
                    visit_feature = saved, parse_str(pinned_name, f"items[{item_id}].name")
            visit = MerchantVisit(
                conn,
                npc,
                stock_pool,
                pools,
                pricing,
                traits,
                merchant,
                player_id,
                market_events,
                slot,
                visit_feature,
                rumors=itinerary.rumors if itinerary else (),
            )
            yield visit
            session.validate_acting_player(player_id)
            if itinerary is not None:
                assert slot is not None
                final = aethos_clock.now()
                if final >= slot.closes_at:
                    slot = traveling_merchant.opening(npc_id, itinerary, final)
                    raise _merchant_absent(npc_id, slot)
    except ToolError as error:
        if slot is None:
            raise
        raise ToolError(f"{error}. leaves_at: {_spoken(slot.leaves_at)}") from error

    if visit.currency is not None:
        event, payload = visit.currency
        await publish_game_event(session.room, event, payload, event_bus=session.event_bus)
    for owner in sorted(merchant.inventory_owners):
        await publish_game_event(
            session.room,
            E.INVENTORY_UPDATED,
            await inventory_payload(owner),
            event_bus=session.event_bus,
            destination_identities=[owner] if owner != player_id else None,
        )


def _spoken(instant: datetime) -> str:
    return spoken_time(instant, aethos_clock.now())


def _merchant_absent(npc_id: str, slot: traveling_merchant.Opening) -> ToolError:
    return ToolError(f"{npc_id} isn't here to trade. returns_at: {_spoken(slot.opens_at)}")


def receipt(visit: "MerchantVisit", payload: dict) -> str:
    """Serialize a merchant receipt with any unreported returns for the actor."""
    returned = [
        {"consignment_id": entry["consignment_id"], "item_id": entry["item_id"], "quantity": entry["quantity"]}
        for entry in visit.merchant.returned
    ]
    if returned:
        payload["returned"] = returned
    if visit.slot is not None:
        payload["leaves_at"] = _spoken(visit.slot.leaves_at)
    if visit.feature is not None:
        feature, name = visit.feature
        quantity = visit.merchant.state["current_inventory"][feature["item_id"]]
        payload["feature_item"] = {
            **feature,
            "name": name,
            "quantity": quantity,
            "in_stock": quantity > 0,
        }
    return json.dumps(payload)


def _alphanumeric(name: str) -> str:
    return "".join(char for char in name.casefold() if char.isalnum())


def _match_merchant_item(item_name: str, names: dict[str, str], merchant_name: str) -> str:
    words = item_name.casefold().split()
    matches = [item_id for item_id, name in names.items() if name.casefold().split() == words]
    if not matches:
        spoken = _alphanumeric(item_name)
        for ending in ("", "s", "es"):
            query = spoken.removesuffix(ending)
            matches = [item_id for item_id, name in names.items() if query and query in _alphanumeric(name)]
            if matches:
                break

    if not matches:
        raise ToolError(f"{merchant_name} doesn't carry {item_name.strip()!r}.")
    if len(matches) > 1:
        choices = ", ".join(f"{names[item_id]} ({item_id})" for item_id in matches)
        raise ToolError(f"Which item did the player mean? {choices}.")
    return matches[0]


def _everyday_supplies(item_ids: list[str], names: dict[str, str]) -> dict | None:
    if not item_ids:
        return None
    mentioned = [{"item_id": item_id, "name": names[item_id]} for item_id in item_ids[:2]]
    spoken = [entry["name"] for entry in mentioned]
    line = ", ".join(spoken) + ", and other everyday supplies" if len(item_ids) > 2 else " and ".join(spoken)
    return {"line": f"I carry {line}.", "items": mentioned}


@function_tool()
@db_tool
async def query_merchant_inventory(context: RunContext[SessionData], npc_id: str, item_name: str = "") -> str:
    """Call on entering a shop and when the player asks about a specific item.

    If a traveling feature is in stock, share its road_story in the merchant's voice.
    Voice each returned rumor hook as the merchant and keep IDs silent. Use purchase_item
    to quote the rumor item and get the player's consent before confirming the purchase.

    Args:
        npc_id: The merchant ID from the present NPCs shared at trade entry.
        item_name: Use "" for a brief shop overview, or pass the name the player asked for.
    """
    async with merchant_visit(context, npc_id, no_pool_verb="trade") as visit:
        pool = visit.pool
        finite_tiers = {
            **{entry["item_id"]: 3 for entry in pool["tier_3_items"]},
            **{entry["item_id"]: 2 for entry in pool["tier_2_items"]},
        }
        tier_1 = pool["tier_1_items"]
        tiers = {**finite_tiers, **dict.fromkeys(tier_1, 1)}
        rumors = await visit.eligible_rumors(visit.rumors)
        rumor_ids = [rumor["item_id"] for rumor in rumors]
        rows = await visit.conn.fetch(
            """SELECT id, data->>'name' AS name, COALESCE(data->'economic_tags', '[]'::jsonb) AS economic_tags
            FROM items WHERE id = ANY($1)""",
            [*tiers, *rumor_ids],
        )
        names = {row["id"]: row["name"] for row in rows}
        tags = {row["id"]: json.loads(row["economic_tags"]) for row in rows}
        rumor_items = {rumor["item_id"]: {**rumor, "name": names[rumor["item_id"]]} for rumor in rumors}
        inventory = visit.merchant.state["current_inventory"]
        items = {
            item_id: {
                "item_id": item_id,
                "name": names[item_id],
                "tier": tier,
                "in_stock": tier == 1 or inventory.get(item_id, 0) > 0,
            }
            for item_id, tier in tiers.items()
        }
        if item_name:
            item_id = _match_merchant_item(item_name, names, visit.npc["name"])
            market = market_field(visit.market_for(tags[item_id]).narration())
            if item_id in rumor_items:
                rumor = rumor_items[item_id]
                return receipt(
                    visit,
                    {
                        "npc_id": npc_id,
                        "item_id": item_id,
                        "name": names[item_id],
                        "in_stock": True,
                        "rumors": [rumor],
                        **market,
                    },
                )
            return receipt(visit, {"npc_id": npc_id, **items[item_id], **market})

        highlights = [items[item_id] for item_id in finite_tiers if items[item_id]["in_stock"]][:4]
        market = visit.market_for(tag for item_tags in tags.values() for tag in item_tags)
        overview = {
            "npc_id": npc_id,
            "highlights": highlights,
            "tier_1_summary": _everyday_supplies(tier_1, names),
            **market_field(market.narration()),
        }
        if visit.slot is not None:
            overview["rumors"] = list(rumor_items.values())
        return receipt(visit, overview)


def _ledger_entry(entry: Consignment, today: int) -> dict:
    return {
        "consignment_id": entry["consignment_id"],
        "item_id": entry["item_id"],
        "quantity": entry["quantity"],
        "sale_day": entry["sale_day"],
        "expiry_day": expires_on(entry),
        "full_price_sp": entry["full_price_sp"],
        "amount_sp": float(proceeds_sp(entry)),
        "status": "ready" if today >= entry["sale_day"] else "pending",
    }


@function_tool()
@db_tool
async def query_merchant_ledger(context: RunContext[SessionData], npc_id: str) -> str:
    """Read the acting player's pending consignments and coin waiting at a present merchant.

    Args:
        npc_id: The merchant ID from the present NPCs shared at trade entry.
    """
    async with merchant_visit(context, npc_id) as visit:
        entries = [
            _ledger_entry(entry, visit.merchant.today)
            for entry in visit.merchant.state["consigned_items"]
            if entry["consignor_id"] == visit.player_id
        ]
        return receipt(visit, {"npc_id": npc_id, "entries": entries})


@function_tool()
@db_tool
async def collect_consignment(context: RunContext[SessionData], npc_id: str, consignment_id: str) -> str:
    """Collect the acting player's coin for one ready consignment from a present merchant.

    Args:
        npc_id: The merchant ID from the present NPCs shared at trade entry.
        consignment_id: The consignment ID returned by query_merchant_ledger.
    """
    async with merchant_visit(context, npc_id) as visit:
        _validate_id(consignment_id, "consignment_id")
        merchant = visit.merchant
        entries = merchant.state["consigned_items"]
        entry = next(
            (entry for entry in [*entries, *merchant.returned] if entry["consignment_id"] == consignment_id), None
        )
        if entry is None or entry["consignor_id"] != visit.player_id:
            raise ToolError("You have no consignment with that ID here.")
        result = {"consignment_id": consignment_id, "item_id": entry["item_id"], "quantity": entry["quantity"]}
        if entry in merchant.returned:
            return receipt(visit, {"status": "returned", **result})
        if merchant.today < entry["sale_day"]:
            raise ToolError("That consignment has not sold yet.")
        amount_sp = proceeds_sp(entry)
        entries.remove(entry)
        await db_mutations_merchant.write_merchant(npc_id, merchant.state, conn=visit.conn)
        await visit.credit(amount_sp / Decimal(visit.pricing["silver_per_gold"]), "consignment")
        return receipt(visit, {"status": "collected", "amount_sp": float(amount_sp), **result})


async def _enter_trade_impl(context: RunContext[SessionData]) -> tuple[Agent, str]:
    from merchant_agent import MerchantAgent

    session = context.userdata
    caller = context.session.current_agent
    location_id = session.location_id
    region = getattr(caller, "_agent_type", None) or await db_content_queries.get_location_region_type(location_id)
    present = await db_queries.get_npcs_at_location(location_id)
    npcs = []
    for npc in present:
        entry = {"id": npc["id"], "name": npc["name"], "voice_id": npc.get("voice_id")}
        if npc.get("role_archetype") == "fence":
            entry["buys"] = "stolen goods"
        npcs.append(entry)
    chat = ChatContext()
    chat.add_message(
        role="system",
        content=f"Present NPCs at {location_id}:\n{json.dumps(npcs)}",
    )

    for message in reversed(caller.chat_ctx.messages()):
        if message.role == "user" and message.text_content:
            chat.add_message(role="user", content=message.text_content)
            break

    merchant = MerchantAgent(
        chat_ctx=chat,
        entry_location_id=location_id,
        entry_npc_ids=frozenset(npc["id"] for npc in present if npc.get("inventory_pool") is not None),
    )
    session.pre_trade_agent_type = region
    return merchant, json.dumps({"status": "entered_trade", "location_id": location_id, "present_npcs": npcs})


@function_tool()
@db_tool
async def conclude_trade(context: RunContext[SessionData]) -> tuple[Agent, str]:
    """Return to ordinary play when the player is finished selling or wants to leave."""
    from gameplay_agent import create_gameplay_agent

    session = context.userdata
    region = session.pre_trade_agent_type or await db_content_queries.get_location_region_type(session.location_id)
    chat = ChatContext()
    chat.add_message(role="system", content="The trade conversation is finished. Continue at the current location.")
    exploration = create_gameplay_agent(region, session.location_id, companion=session.companion, chat_ctx=chat)
    session.pre_trade_agent_type = None
    return exploration, json.dumps({"status": "concluded_trade"})
