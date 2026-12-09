"""Tiered inventory pool catalog and merchant bindings."""

import json
from collections.abc import Collection
from typing import Literal, NotRequired, TypedDict, cast

import asyncpg

from catalog_parse import parse_dict, parse_str
from world_schema import schema_enum, validate_world_row

MERCHANT_KINDS = schema_enum("inventory_pools.schema.json", "$defs", "merchant_kind")


class InventoryPoolTier2(TypedDict):
    item_id: str
    quantity_by_settlement: dict[str, list[int]]


class InventoryPoolTier3(TypedDict):
    item_id: str
    settlements: list[str]
    presence_chance: int | float
    restock_check: str
    rotation_group: NotRequired[str]
    quantity: NotRequired[list[int]]


class InventoryPool(TypedDict):
    id: str
    name: str
    type: str
    merchant_kind: str
    sink_category: str
    buys: Literal["all"] | list[str]
    buys_rarities: list[str]
    tier_1_items: list[str]
    tier_2_items: list[InventoryPoolTier2]
    tier_3_items: list[InventoryPoolTier3]


def _reference(value: str, vocabulary: Collection[str], ctx: str) -> str:
    if value not in vocabulary:
        raise ValueError(f"{ctx} contains unknown value {value!r}")
    return value


def _quantity(raw: list, ctx: str) -> list[int]:
    minimum, maximum = map(int, raw)
    if minimum > maximum:
        raise ValueError(f"{ctx} minimum exceeds maximum")
    return [minimum, maximum]


def _parse_pool(pool_id: str, raw: object, item_ids: set[str], types: set[str], rarities: set[str]) -> InventoryPool:
    validate_world_row("inventory_pools", "inventory_pools.json", pool_id, raw)
    data = cast(InventoryPool, raw)
    ctx = f"inventory_pools[{pool_id}]"
    seen: set[str] = set()
    for tier, ids in enumerate(
        (
            data["tier_1_items"],
            [row["item_id"] for row in data["tier_2_items"]],
            [row["item_id"] for row in data["tier_3_items"]],
        ),
        1,
    ):
        for index, item_id in enumerate(ids):
            entry = f"{ctx}.tier_{tier}_items[{index}]"
            field = entry if tier == 1 else f"{entry}.item_id"
            _reference(item_id, item_ids, field)
            if item_id in seen:
                raise ValueError(f"{field} contains duplicate item {item_id!r}")
            seen.add(item_id)
    buys = data["buys"]
    if buys != "all":
        for value in buys:
            _reference(value, types, f"{ctx}.buys")
    for rarity in data["buys_rarities"]:
        _reference(rarity, rarities, f"{ctx}.buys_rarities")
    tier_2 = [
        InventoryPoolTier2(
            item_id=row["item_id"],
            quantity_by_settlement={
                size: _quantity(bounds, f"{ctx}.tier_2_items[{index}].quantity_by_settlement.{size}")
                for size, bounds in row["quantity_by_settlement"].items()
            },
        )
        for index, row in enumerate(data["tier_2_items"])
    ]
    tier_3: list[InventoryPoolTier3] = []
    for index, row in enumerate(data["tier_3_items"]):
        stock = row.copy()
        if "quantity" in row:
            stock["quantity"] = _quantity(row["quantity"], f"{ctx}.tier_3_items[{index}].quantity")
        tier_3.append(stock)
    return {**data, "id": pool_id, "tier_2_items": tier_2, "tier_3_items": tier_3}


def parse_inventory_pools(rows: list[dict], item_rows: list[dict]) -> dict[str, InventoryPool]:
    if not item_rows:
        raise ValueError("items produced no rows")
    if not rows:
        raise ValueError("inventory_pools produced no rows")
    item_ids: set[str] = set()
    types: set[str] = set()
    rarities: set[str] = set()
    for row in item_rows:
        data = row["data"]
        item_ids.add(row["id"])
        types.add(data["type"])
        rarities.add(data["rarity"])

    return {row["id"]: _parse_pool(row["id"], row["data"], item_ids, types, rarities) for row in rows}


def bound_inventory_pools(rows: list[dict], pools: dict[str, InventoryPool]) -> dict[str, InventoryPool]:
    bound: set[str] = set()
    for row in rows:
        ctx = f"npcs[{row['id']}].inventory_pool"
        data = parse_dict(row["data"], f"npcs[{row['id']}]")
        if "inventory_pool" not in data:
            raise ValueError(f"{ctx} is required")
        binding = data["inventory_pool"]
        if binding is not None:
            pool_id = parse_str(binding, ctx)
            if pool_id not in pools:
                raise ValueError(f"{ctx} references unknown pool {pool_id!r}")
            bound.add(pool_id)
    return {pool_id: pools[pool_id] for pool_id in sorted(bound)}


async def get_inventory_pools(*, conn: asyncpg.Connection, extra_pool: str | None = None) -> dict[str, InventoryPool]:
    pools = await conn.fetch("SELECT id, data FROM inventory_pools")
    items = await conn.fetch("SELECT id, data FROM items")
    npcs = await conn.fetch("SELECT id, data FROM npcs")
    catalog = parse_inventory_pools(
        [{"id": row["id"], "data": json.loads(row["data"])} for row in pools],
        [{"id": row["id"], "data": json.loads(row["data"])} for row in items],
    )
    bound = bound_inventory_pools([{"id": row["id"], "data": json.loads(row["data"])} for row in npcs], catalog)
    if extra_pool is not None:
        bound[extra_pool] = catalog[extra_pool]
    return bound
