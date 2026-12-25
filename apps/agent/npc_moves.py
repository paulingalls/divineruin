"""Persistent NPC relocation policy and storage."""

import json
import logging
from datetime import datetime
from typing import NamedTuple

import asyncpg

from content_retirement import is_retired

logger = logging.getLogger(__name__)

# The move is shared. The destination must be visible in the reader's release.
MOVES_AT_INSTANT = """
    SELECT move.npc_id, move.location_id, place.id AS visible_location
    FROM public.npc_moves move
    LEFT JOIN locations place ON place.id = move.location_id
    WHERE move.moved_at <= $2
"""


class NPCMove(NamedTuple):
    visible_location: str | None


async def read_moves(
    npc_ids: list[str], instant: datetime, conn: asyncpg.Connection | asyncpg.Pool
) -> dict[str, NPCMove]:
    if not npc_ids:
        return {}
    rows = await conn.fetch(
        f"WITH moves AS ({MOVES_AT_INSTANT}) SELECT * FROM moves WHERE npc_id = ANY($1::text[])",
        npc_ids,
        instant,
    )
    return {row["npc_id"]: NPCMove(row["visible_location"]) for row in rows}


def move_kind_refusal(npc: dict) -> str | None:
    if npc.get("itinerary") is not None:
        return "has an itinerary"
    if npc.get("inventory_pool") is not None:
        return "has merchant stock"
    return None


def move_end_reason(npc: dict | None, location: dict | None) -> str | None:
    if npc is None:
        return "NPC was removed"
    if location is None:
        return "location was removed"
    if is_retired(npc):
        return "NPC was retired"
    if is_retired(location):
        return "location was retired"
    return move_kind_refusal(npc)


class EndedMove(NamedTuple):
    npc_id: str
    location_id: str
    reason: str

    def describe(self) -> str:
        return f"NPC move {self.npc_id} to {self.location_id} ended: {self.reason}"


async def ended_moves(conn: asyncpg.Connection, npcs: dict[str, dict], locations: dict[str, dict]) -> list[EndedMove]:
    rows = await conn.fetch("SELECT npc_id, location_id FROM public.npc_moves ORDER BY npc_id")
    return [
        EndedMove(npc, location, reason)
        for npc, location in rows
        if (reason := move_end_reason(npcs.get(npc), locations.get(location))) is not None
    ]


async def end_unsupported_moves(
    conn: asyncpg.Connection, npcs: dict[str, dict] | None, locations: dict[str, dict] | None
) -> list[EndedMove]:
    await conn.execute("LOCK TABLE public.npc_moves IN SHARE ROW EXCLUSIVE MODE")
    if npcs is None:
        npcs = {row["id"]: json.loads(row["data"]) for row in await conn.fetch("SELECT id, data FROM public.npcs")}
    if locations is None:
        locations = {
            row["id"]: json.loads(row["data"]) for row in await conn.fetch("SELECT id, data FROM public.locations")
        }
    ended = await ended_moves(conn, npcs, locations)
    if ended:
        await conn.execute(
            "DELETE FROM public.npc_moves WHERE npc_id = ANY($1::text[])", [move.npc_id for move in ended]
        )
    return ended


async def move_npc(
    npc_id: str, location_id: str, instant: datetime, conn: asyncpg.Connection | asyncpg.Pool | None
) -> None:
    if not isinstance(conn, asyncpg.Connection) or not conn.is_in_transaction():
        raise ValueError("move_npc requires a transaction")
    # A pinned session must check the current release after any concurrent seed.
    await conn.execute("LOCK TABLE public.npc_moves IN ROW EXCLUSIVE MODE")
    [endpoints] = await conn.fetch(
        """
        SELECT (SELECT data FROM public.npcs WHERE id = $1),
               (SELECT data FROM public.locations WHERE id = $2)
        """,
        npc_id,
        location_id,
    )
    npc, location = endpoints
    reason = move_end_reason(
        json.loads(npc) if npc is not None else None, json.loads(location) if location is not None else None
    )
    if reason is not None:
        logger.warning("Skipped NPC move %s to %s: %s", npc_id, location_id, reason)
        return
    await conn.execute(
        """
        INSERT INTO public.npc_moves (npc_id, location_id, moved_at) VALUES ($1, $2, $3)
        ON CONFLICT (npc_id) DO UPDATE SET location_id = EXCLUDED.location_id, moved_at = EXCLUDED.moved_at
        WHERE npc_moves.location_id <> EXCLUDED.location_id
        """,
        npc_id,
        location_id,
        instant,
    )
