"""Persist the gameplay HP ceiling alongside the inputs that determine it."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import cast

import asyncpg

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
    hp = player.get("hp", {})
    if "max" in hp:
        maximum = effective_max_hp(player, hp["max"])
        await conn.execute(
            "UPDATE players SET data = jsonb_set(data, '{hp,effective_max}', to_jsonb($2::int)) "
            "WHERE player_id = $1 AND data #> '{hp,effective_max}' IS DISTINCT FROM to_jsonb($2::int)",
            player_id,
            maximum,
        )
        hp["effective_max"] = maximum
    return player
