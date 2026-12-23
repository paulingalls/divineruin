"""Lazy merchant state and settlement writes on the caller's transaction."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import cast

import asyncpg
from livekit.agents.llm import ToolError

import aethos_clock
import db
import db_mutations
from aethos_clock import aethos_day
from consignment import Consignment, expires_on, read_ledger
from inventory_pools import InventoryPool
from merchant_purse import MerchantState, require_visit_feature
from merchant_restock import daily_restock_at_dawn, roll_visit_cart
from purchase_pricing import PurchaseQuote
from traveling_merchant import FeatureItem, Opening, cart_pool


@dataclass
class LockedMerchant:
    state: MerchantState
    today: int
    revision: int
    returned: list[Consignment]
    inventory_owners: set[str]


@dataclass(frozen=True)
class VisitCart:
    opening: Opening
    exotics: InventoryPool
    feature: FeatureItem


def aethos_today() -> int:
    return aethos_day(aethos_clock.now())


async def _other_release_stock(
    inventory: dict[str, int], pool: InventoryPool, conn: asyncpg.Connection
) -> dict[str, int]:
    stocked_ids = {entry["item_id"] for entry in [*pool["tier_2_items"], *pool["tier_3_items"]]}
    outside_pool = {}
    for item_id, count in inventory.items():
        if type(count) is not int:
            raise ValueError(f"Inventory count for {item_id!r} must be an integer: {count!r}")
        if count < 0:
            raise ValueError(f"Inventory count for {item_id!r} must be nonnegative: {count}")
        if item_id not in stocked_ids:
            outside_pool[item_id] = count
    if outside_pool:
        known = set()
        if db.pinned_content_release() is not None:
            known = {
                row["id"]
                for row in await conn.fetch("SELECT id FROM public.items WHERE id = ANY($1)", list(outside_pool))
            }
        if unknown := outside_pool.keys() - known:
            raise ValueError(f"Untracked inventory item {min(unknown)!r} for pool {pool['id']}")
    return outside_pool


async def lock_merchant(
    npc_id: str,
    allocation: int,
    player_id: str,
    *,
    pool: InventoryPool,
    size: str,
    traits: Sequence[str],
    pricing: dict,
    conn: asyncpg.Connection,
    cart: VisitCart | None = None,
) -> LockedMerchant:
    inserted = await conn.fetchval(
        """
        INSERT INTO merchant_state (npc_id, data) VALUES ($1, '{}'::jsonb)
        ON CONFLICT (npc_id) DO NOTHING RETURNING npc_id
        """,
        npc_id,
    )
    raw = await conn.fetchval("SELECT data FROM merchant_state WHERE npc_id = $1 FOR UPDATE", npc_id)
    if raw is None:
        raise RuntimeError(f"Missing merchant state after initialization: {npc_id}")

    today = cart.opening.today if cart is not None else aethos_today()
    state = cast(MerchantState, json.loads(raw))
    needs_stock = "current_inventory" not in state
    previous = None
    other_stock = {}
    if not needs_stock:
        inventory = state["current_inventory"]
        previous_pool = cart_pool(pool, cart.exotics, require_visit_feature(state)) if cart is not None else pool
        other_stock = await _other_release_stock(inventory, previous_pool, conn)
        previous = (state["last_restock_day"], inventory)
    entries = [] if inserted else read_ledger(state["consigned_items"])
    remaining: list[Consignment] = []
    expired: list[Consignment] = []
    for entry in entries:
        (expired if today >= expires_on(entry) else remaining).append(entry)
    owners = {entry["consignor_id"] for entry in expired}
    locked = await conn.fetch(
        "SELECT player_id FROM players WHERE player_id = ANY($1) ORDER BY player_id FOR UPDATE",
        sorted(owners | {player_id}),
    )
    locked_ids = {row["player_id"] for row in locked}
    if player_id not in locked_ids:
        raise ToolError(f"Unknown player: {player_id}")
    if missing := owners - locked_ids:
        raise ValueError(f"Consignors missing from players: {sorted(missing)}")

    restock = inserted is not None or state["last_restock_day"] < today
    if cart is not None:
        visit_id = cart.opening.visit_id
        refresh_stock = state.get("visit_id") != visit_id
        if refresh_stock:
            state["current_inventory"] = roll_visit_cart(visit_id, pool, cart.exotics)
            state["current_inventory"][cart.feature["item_id"]] = 1
            state["feature_item"] = cart.feature
            state["visit_id"] = visit_id
    else:
        refresh_stock = restock or needs_stock
        if refresh_stock:
            state["current_inventory"] = daily_restock_at_dawn(
                pool, size, traits, npc_id, today, previous, pricing=pricing
            )
    if refresh_stock and other_stock:
        state["current_inventory"] = other_stock | state["current_inventory"]
    if restock:
        state.update(current_gold_sp=allocation, max_gold_sp=allocation, last_restock_day=today, buyback_history={})
    for entry in expired:
        await db_mutations.add_inventory_item(
            entry["consignor_id"], entry["item_id"], entry["quantity"], tainted=False, conn=conn
        )
    # Only the owner's successful visit consumes the notice. Inventory is restored at expiry.
    unreported = read_ledger(state.pop("unreported_returns", []))
    returned = []
    other_returns = []
    for entry in [*unreported, *expired]:
        (returned if entry["consignor_id"] == player_id else other_returns).append(entry)
    if other_returns:
        state["unreported_returns"] = other_returns
    state["consigned_items"] = remaining
    if restock or refresh_stock or expired or returned:
        await write_merchant(npc_id, state, conn=conn)

    revision = await conn.fetchval("SELECT inventory_revision FROM players WHERE player_id = $1", player_id)
    return LockedMerchant(state, today, cast(int, revision), returned, owners)


async def record_sale(
    npc_id: str, state: MerchantState, item_id: str, quantity: int, total_sp: int, *, conn: asyncpg.Connection
) -> None:
    state["current_gold_sp"] -= total_sp
    history = state["buyback_history"]
    history[item_id] = history.get(item_id, 0) + quantity
    await write_merchant(npc_id, state, conn=conn)


async def record_purchase(
    npc_id: str, state: MerchantState, item_id: str, quantity: int, quote: PurchaseQuote, *, conn: asyncpg.Connection
) -> None:
    if quote.stock_count is not None:
        state["current_inventory"][item_id] = quote.stock_count - quantity
    state["current_gold_sp"] += quote.total_price_sp
    await write_merchant(npc_id, state, conn=conn)


async def write_merchant(npc_id: str, state: MerchantState, *, conn: asyncpg.Connection) -> None:
    await conn.execute("UPDATE merchant_state SET data = $2::jsonb WHERE npc_id = $1", npc_id, json.dumps(state))
