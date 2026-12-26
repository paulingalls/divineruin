"""Player location and experience changes and their transaction receipts."""

import json

import asyncpg

import db
import play_events
from db_transactions import write_transaction
from player_projections import stamp_player_projections


async def update_player_location(
    player_id: str, location_id: str, *, conn: asyncpg.Connection | asyncpg.Pool | None = None
) -> None:
    async with write_transaction(conn or await db.get_pool(), join_existing=True) as connection:
        old_location = await play_events.lock_location(connection, player_id)
        await connection.execute(
            "UPDATE players SET data = jsonb_set(data, '{location_id}', $2::jsonb) WHERE player_id = $1",
            player_id,
            json.dumps(location_id),
        )
        await play_events.location(connection, player_id, old_location, location_id)


async def update_player_xp(
    player_id: str,
    new_xp: int,
    new_level: int,
    *,
    conn: asyncpg.Connection,
    award: tuple[str, int, int] | None = None,
) -> None:
    await conn.execute(
        """
        UPDATE players
        SET data = jsonb_set(jsonb_set(data, '{xp}', $2::jsonb), '{level}', $3::jsonb)
        WHERE player_id = $1
        """,
        player_id,
        json.dumps(new_xp),
        json.dumps(new_level),
    )
    await stamp_player_projections(player_id, conn=conn)
    if award is not None:
        source, amount, level_before = award
        await play_events.append(
            conn,
            player_id,
            "xp",
            {
                "source": source,
                "amount": amount,
                "level_before": level_before,
                "level_after": new_level,
            },
        )
