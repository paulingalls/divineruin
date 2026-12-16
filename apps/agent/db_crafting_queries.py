"""Database reads for crafting state."""

import json
from typing import cast

import asyncpg

import db


async def get_crafting_skill_counter(player_id: str, *, conn: asyncpg.Connection | asyncpg.Pool | None = None) -> int:
    """Read the player's hidden Crafting skill counter (story-006). Defaults to 0."""
    _conn = conn or await db.get_pool()
    counter = await _conn.fetchval(
        "SELECT counter FROM player_crafting_skill_counter WHERE player_id = $1",
        player_id,
    )
    return counter or 0


async def count_player_known_recipes(player_id: str, *, conn: asyncpg.Connection | asyncpg.Pool | None = None) -> int:
    """Count recipes a player knows — the slot-capacity input for _learn_recipe_impl."""
    _conn = conn or await db.get_pool()
    count = await _conn.fetchval("SELECT COUNT(*) FROM player_known_recipes WHERE player_id = $1", player_id)
    return count or 0


async def get_player_known_recipe_ids(
    player_id: str, *, conn: asyncpg.Connection | asyncpg.Pool | None = None
) -> set[str]:
    """The set of recipe_ids a player knows — the pre-flight Check 1 (Knowledge) input."""
    _conn = conn or await db.get_pool()
    rows = await _conn.fetch("SELECT recipe_id FROM player_known_recipes WHERE player_id = $1", player_id)
    return {row["recipe_id"] for row in rows}


async def get_player_materials(
    player_id: str,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
    for_update: bool = False,
    allow_tainted: bool = False,
    stolen_only: bool = False,
) -> dict[str, int]:
    from inventory_allocation import eligible_totals, read_stacks

    rows = await read_stacks(conn or await db.get_pool(), player_id, for_update=for_update)
    return eligible_totals(rows, allow_tainted=allow_tainted, stolen_only=stolen_only)


async def read_workspace_access(
    player_id: str, location_id: str, *, conn: asyncpg.Connection | asyncpg.Pool | None = None
) -> list[str]:
    connection = conn or await db.get_pool()
    return cast(list[str], await connection.fetchval("SELECT accessible_workspaces($1, $2)", player_id, location_id))


async def blessed_craft_bounds(player_id: str, minimum: int, maximum: int, *, conn: asyncpg.Connection) -> dict:
    """Load the craft bounds and optional blessing within the insert transaction."""
    raw = await conn.fetchval("SELECT blessed_craft_bounds($1, $2, $3)", player_id, minimum, maximum)
    return json.loads(cast(str, raw))
