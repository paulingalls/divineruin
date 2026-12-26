"""Queries over committed ledger rows at acceptance boundaries."""

import json
from decimal import Decimal

import asyncpg

from world_schema import validate_world_row


async def ledger_rows(pool: asyncpg.Pool, player_id: str, kind: str) -> list[tuple[str | None, dict]]:
    rows = await pool.fetch(
        "SELECT session_id, data FROM play_events WHERE player_id=$1 AND kind=$2 ORDER BY id", player_id, kind
    )
    result = []
    for row in rows:
        data = json.loads(row["data"], parse_float=Decimal)
        validate_world_row("play_event", "play_events", player_id, {"kind": kind, "data": data})
        result.append((row["session_id"], data))
    return result
