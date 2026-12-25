"""Database reads for relationship state."""

import json
from datetime import datetime

import asyncpg

import aethos_clock
import db
import db_content_queries
from standing_fade import NpcLookup, effective_disposition


async def get_npc_disposition(
    npc_id: str,
    player_id: str,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
    for_update: bool = False,
    npc: dict | NpcLookup | None = NpcLookup.UNLOADED,
    instant: datetime | None = None,
) -> str | None:
    _conn = conn or await db.get_pool()
    sql = "SELECT data, updated_at FROM npc_dispositions WHERE npc_id = $1 AND player_id = $2"
    if for_update:
        sql += " FOR UPDATE"
    row = await _conn.fetchrow(sql, npc_id, player_id)
    if row is None:
        return None
    stored = json.loads(row["data"]).get("disposition")
    if stored is None:
        return None
    if isinstance(npc, NpcLookup):
        npc = await db_content_queries.get_npc(npc_id, conn=_conn)
    now = instant if instant is not None else aethos_clock.now()
    return effective_disposition(stored, npc, now - row["updated_at"], aethos_clock.world_clock().real_day)


async def get_player_faction_reputation(
    player_id: str,
    faction_id: str,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> int | None:
    """Return the player's int reputation with a faction, or None if no row (story-008).

    Reads player_reputation.data["value"] — this query forward-defines that shape; no
    writer ships yet, so a missing row (None) is the common case and the stance-gate caller
    defaults it to neutral. A read-only stance input, so no FOR UPDATE lock path.
    """
    _conn = conn or await db.get_pool()
    row = await _conn.fetchrow(
        "SELECT data FROM player_reputation WHERE player_id = $1 AND faction_id = $2",
        player_id,
        faction_id,
    )
    if row is None:
        return None
    data = json.loads(row["data"])
    return data.get("value")


async def get_companion_relationship(
    player_id: str,
    companion_id: str,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> dict | None:
    """Return companion relationship state, or None if no row (M6.4 / story-003).

    Returns {relationship_tier, session_count, affinity, session_memories}. relationship_tier is
    a denormalized cache for external readers; session_count + affinity are the authoritative
    HYBRID inputs and every agent-side consumer re-derives the rank via
    companion_relationship.effective_tier_rank rather than trusting the cached column. Written by
    db_mutations_companion.upsert_companion_relationship; a missing row means a never-met companion.
    """
    _conn = conn or await db.get_pool()
    row = await _conn.fetchrow(
        """
        SELECT relationship_tier, session_count, affinity, session_memories
        FROM companion_relationships
        WHERE player_id = $1 AND companion_id = $2
        """,
        player_id,
        companion_id,
    )
    if row is None:
        return None
    memories = row["session_memories"]
    return {
        "relationship_tier": row["relationship_tier"],
        "session_count": row["session_count"],
        "affinity": row["affinity"],
        "session_memories": json.loads(memories) if isinstance(memories, str) else memories,
    }


async def get_npc_dispositions(
    npcs_by_id: dict[str, dict],
    player_id: str,
    instant: datetime,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> dict[str, str]:
    """Batch-fetch effective overrides for the loaded NPCs."""
    if not npcs_by_id:
        return {}
    _conn = conn or await db.get_pool()
    rows = await _conn.fetch(
        "SELECT npc_id, data, updated_at FROM npc_dispositions WHERE npc_id = ANY($1) AND player_id = $2",
        list(npcs_by_id),
        player_id,
    )
    real_day = aethos_clock.world_clock().real_day
    return {
        row["npc_id"]: effective_disposition(stored, npcs_by_id[row["npc_id"]], instant - row["updated_at"], real_day)
        for row in rows
        if (stored := json.loads(row["data"]).get("disposition")) is not None
    }
