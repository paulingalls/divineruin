"""Atomic owner revision and item/material inventory projection."""

import json
from typing import cast

import asyncpg

import db
from world_schema import validate_world_row


async def get_inventory_snapshot(player_id: str, *, conn=None) -> dict:
    connection = conn or await db.get_pool()
    snapshot = await connection.fetchval("SELECT inventory_snapshot($1)", player_id)
    projection = json.loads(cast(str, snapshot))
    validate_world_row("wire/inventory_snapshot", "wire/inventory_snapshot.schema.json", player_id, projection)
    return projection


async def get_player_inventory(player_id: str, *, conn: asyncpg.Connection | asyncpg.Pool | None = None) -> list[dict]:
    return (await get_inventory_snapshot(player_id, conn=conn))["inventory"]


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
