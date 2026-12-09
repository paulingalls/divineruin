"""Atomic owner revision and item/material inventory projection."""

import json

import asyncpg

import db
from asset_utils import compute_item_image_url
from item_effects import parse_item_row
from world_schema import validate_world_row


def project_inventory(rows) -> list[dict]:
    results = []
    for row in rows:
        if row["item_id"] is None:
            continue
        if row["item_data"] is not None:
            item = parse_item_row(row["item_id"], json.loads(row["item_data"]))
        elif row["material_data"] is not None:
            item = json.loads(row["material_data"])
            validate_world_row("materials_catalog", "materials_catalog.json", row["item_id"], item)
            item["type"] = "material"
        else:
            raise ValueError(f"Inventory id {row['item_id']!r} has no item or material catalog entry")
        slot = json.loads(row["slot_data"])
        item["slot_info"] = slot
        item["tainted"] = row["tainted"]
        item["stolen_from"] = row["stolen_from"]
        image_url = compute_item_image_url(item)
        if image_url:
            item["image_url"] = image_url
        results.append(item)
    return results


async def _read_inventory_rows(
    player_id: str, *, conn: asyncpg.Connection | asyncpg.Pool | None
) -> list[asyncpg.Record]:
    connection = conn or await db.get_pool()
    return await connection.fetch(
        """
        SELECT p.inventory_revision::text, pi.item_id, pi.tainted, pi.stolen_from, i.data AS item_data,
               m.data AS material_data, pi.data AS slot_data
        FROM players p
        LEFT JOIN player_inventory pi ON pi.player_id = p.player_id
        LEFT JOIN items i ON i.id = pi.item_id
        LEFT JOIN materials_catalog m ON m.id = pi.item_id
        WHERE p.player_id = $1
        ORDER BY pi.item_id, pi.tainted, pi.stolen_from NULLS FIRST
        """,
        player_id,
    )


async def get_inventory_snapshot(player_id: str, *, conn=None) -> dict:
    rows = await _read_inventory_rows(player_id, conn=conn)
    if not rows:
        raise ValueError(f"Unknown inventory owner {player_id!r}")
    return {
        "player_id": player_id,
        "inventory_revision": rows[0]["inventory_revision"],
        "inventory": project_inventory(rows),
    }


async def get_player_inventory(player_id: str, *, conn: asyncpg.Connection | asyncpg.Pool | None = None) -> list[dict]:
    return project_inventory(await _read_inventory_rows(player_id, conn=conn))


async def get_inventory_item(
    player_id: str,
    item_id: str,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
    for_update: bool = False,
    tainted: bool = False,
    stolen_from: str | None = None,
) -> dict | None:
    _conn = conn or await db.get_pool()
    sql = """SELECT data FROM player_inventory WHERE player_id = $1 AND item_id = $2 AND tainted = $3
             AND stolen_from IS NOT DISTINCT FROM $4"""
    if for_update:
        sql += " FOR UPDATE"
    row = await _conn.fetchrow(sql, player_id, item_id, tainted, stolen_from)
    if row is None:
        return None
    return json.loads(row["data"])
