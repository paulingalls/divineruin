"""Recipe eligibility and concrete stack deductions under inventory locks."""

import json

import asyncpg

import db
import db_mutations
from db_mutations_inventory import transact_inventory


async def read_stacks(connection, player_id, *, for_update=False):
    query = """SELECT item_id, tainted, stolen_from, COALESCE((data->>'quantity')::int, 1) AS quantity
        FROM player_inventory WHERE player_id = $1 ORDER BY item_id, tainted, stolen_from NULLS FIRST"""
    if for_update:
        query += " FOR UPDATE"
    return await connection.fetch(query, player_id)


def eligible_stacks(rows, *, allow_tainted=False, stolen_only=False):
    return [
        row for row in rows if (row["stolen_from"] is not None) == stolen_only and (allow_tainted or not row["tainted"])
    ]


def eligible_totals(rows, *, allow_tainted=False, stolen_only=False):
    totals = {}
    for row in eligible_stacks(rows, allow_tainted=allow_tainted, stolen_only=stolen_only):
        totals[row["item_id"]] = totals.get(row["item_id"], 0) + row["quantity"]
    return totals


def allocate_stacks(rows, allocation, *, allow_tainted=False):
    available = eligible_totals(rows, allow_tainted=allow_tainted)
    for item_id, quantity in allocation.items():
        if quantity < 0 or available.get(item_id, 0) < quantity:
            raise ValueError(f"consume_player_materials: allocation exceeds held quantity for {item_id}")
    usable = eligible_stacks(rows, allow_tainted=allow_tainted)
    deductions = []
    for item_id, quantity in sorted(allocation.items()):
        for row in sorted((r for r in usable if r["item_id"] == item_id), key=lambda r: not r["tainted"]):
            take = min(quantity, row["quantity"])
            if take:
                deductions.append((item_id, row["tainted"], row["stolen_from"], row["quantity"] - take))
                quantity -= take
    return deductions


async def consume(connection, player_id, allocation, *, allow_tainted=False):
    rows = await read_stacks(connection, player_id, for_update=True)
    deductions = allocate_stacks(rows, allocation, allow_tainted=allow_tainted)
    for item_id, tainted, mark, remaining in deductions:
        if remaining:
            await connection.execute(
                "UPDATE player_inventory SET data = jsonb_set(data, '{quantity}', $3::jsonb) "
                "WHERE player_id = $1 AND item_id = $2 AND tainted = $4 AND stolen_from IS NOT DISTINCT FROM $5",
                player_id,
                item_id,
                json.dumps(remaining),
                tainted,
                mark,
            )
        else:
            await db_mutations.remove_inventory_item(
                player_id, item_id, tainted=tainted, stolen_from=mark, conn=connection
            )


async def consumable_stacks(
    owner_id: str,
    item_id: str,
    *,
    tainted: bool = False,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
    for_update: bool = False,
) -> list[tuple[str | None, dict]]:
    connection = conn or await db.get_pool()
    query = """SELECT stolen_from, data FROM player_inventory
        WHERE player_id = $1 AND item_id = $2 AND tainted = $3
          AND COALESCE((data->>'quantity')::int, 1) > 0
        ORDER BY stolen_from IS NOT NULL, stolen_from"""
    if for_update:
        query += " FOR UPDATE"
    rows = await connection.fetch(query, owner_id, item_id, tainted)
    return [(row["stolen_from"], json.loads(row["data"])) for row in rows]


async def first_consumable_stack(
    owner_id: str,
    item_id: str,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
    for_update: bool = False,
) -> tuple[str | None, dict] | None:
    return next(iter(await consumable_stacks(owner_id, item_id, conn=conn, for_update=for_update)), None)


def purification_output(source_item_id):
    if source_item_id == "corruption_saturated_stone":
        raise ValueError("corruption_saturated_stone is unpurifiable")
    return "battleaxe_common" if source_item_id == "salvageable_weapon" else source_item_id


async def credit_clean(connection, owner_id, source_item_id, quantity, *, stolen_from: str | None = None):
    """Credit purified units on the caller's transaction; escrow callers must not debit held stacks."""
    output_id = purification_output(source_item_id)
    if quantity <= 0:
        raise ValueError("Purification requires a positive quantity")
    await db_mutations.add_inventory_item(
        owner_id, output_id, quantity, tainted=False, stolen_from=stolen_from, conn=connection
    )
    return output_id


async def purify_held_stack(connection, owner_id, source_item_id):
    """Move one whole held tainted stack using the caller's transaction and owner locks."""
    purification_output(source_item_id)
    rows = await consumable_stacks(owner_id, source_item_id, tainted=True, conn=connection, for_update=True)
    if not rows:
        raise ValueError(f"No tainted stack of {source_item_id} is held by {owner_id}")
    mark, slot = rows[0]
    quantity = slot.get("quantity", 1)
    await db_mutations.remove_inventory_item(owner_id, source_item_id, tainted=True, stolen_from=mark, conn=connection)
    output_id = await credit_clean(connection, owner_id, source_item_id, quantity, stolen_from=mark)
    result = dict(player_id=owner_id, source_item_id=source_item_id, item_id=output_id, quantity=quantity)
    if mark is not None:
        result["stolen_from"] = mark
    return result


async def escrow_purification(connection, owner_id: str, item_id: str, quantity: int) -> list[dict] | None:
    rows = await consumable_stacks(owner_id, item_id, tainted=True, conn=connection, for_update=True)
    if sum(slot.get("quantity", 1) for _, slot in rows) < quantity:
        return None
    sources = []
    for mark, slot in rows:
        if not quantity:
            break
        held = slot.get("quantity", 1)
        take = min(held, quantity)
        if take == held:
            await db_mutations.remove_inventory_item(owner_id, item_id, tainted=True, stolen_from=mark, conn=connection)
        else:
            await transact_inventory(owner_id, item_id, -take, tainted=True, stolen_from=mark, conn=connection)
        sources.append({"stolen_from": mark, "quantity": take})
        quantity -= take
    return sources
