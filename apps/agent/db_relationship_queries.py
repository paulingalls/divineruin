"""Database reads for relationship state."""

import json

import asyncpg

import db


async def get_npc_disposition(
    npc_id: str,
    player_id: str,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
    for_update: bool = False,
) -> str | None:
    _conn = conn or await db.get_pool()
    sql = "SELECT data FROM npc_dispositions WHERE npc_id = $1 AND player_id = $2"
    if for_update:
        sql += " FOR UPDATE"
    row = await _conn.fetchrow(sql, npc_id, player_id)
    if row is None:
        return None
    data = json.loads(row["data"])
    return data.get("disposition")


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
    npc_ids: list[str], player_id: str, *, conn: asyncpg.Connection | asyncpg.Pool | None = None
) -> dict[str, str]:
    """Batch-fetch dispositions for multiple NPCs. Returns {npc_id: disposition}."""
    if not npc_ids:
        return {}
    _conn = conn or await db.get_pool()
    rows = await _conn.fetch(
        "SELECT npc_id, data FROM npc_dispositions WHERE npc_id = ANY($1) AND player_id = $2",
        npc_ids,
        player_id,
    )
    return {row["npc_id"]: json.loads(row["data"]).get("disposition", "neutral") for row in rows}
