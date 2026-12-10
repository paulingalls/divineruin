"""Persist gameplay projections alongside the player data that determines them."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import cast

import asyncpg

from patron_favor import get_patron_tier
from patron_passives import effective_max_hp


@asynccontextmanager
async def player_write_transaction(source: asyncpg.Connection | asyncpg.Pool) -> AsyncIterator[asyncpg.Connection]:
    if isinstance(source, asyncpg.Pool):
        async with source.acquire() as connection, connection.transaction():
            yield cast(asyncpg.Connection, connection)
    else:
        async with source.transaction():
            yield source


async def stamp_player_projections(player_id: str, *, conn: asyncpg.Connection) -> dict:
    """Read and stamp the post-write row within the caller's transaction."""
    raw = await conn.fetchval("SELECT data FROM players WHERE player_id = $1 FOR UPDATE", player_id)
    if raw is None:
        raise ValueError(f"missing player row: {player_id}")
    player = json.loads(raw)
    projections = {}
    favor = player.get("divine_favor")
    if favor is not None:
        favor["tier"] = get_patron_tier(favor)
        projections["divine_favor"] = favor
    hp = player.get("hp")
    if hp is not None and "max" in hp:
        hp["effective_max"] = effective_max_hp(player, hp["max"])
        projections["hp"] = hp
    if projections:
        await conn.execute(
            "UPDATE players SET data = data || $2::jsonb "
            "WHERE player_id = $1 AND data IS DISTINCT FROM data || $2::jsonb",
            player_id,
            json.dumps(projections),
        )
    return player
