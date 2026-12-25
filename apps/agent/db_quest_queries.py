"""Database reads for quests, player flags, and session summaries."""

import json
from datetime import UTC

import asyncpg

import db
from quest_path import project_quest


async def get_player_quest(
    player_id: str,
    quest_id: str,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
    for_update: bool = False,
) -> dict | None:
    _conn = conn or await db.get_pool()
    sql = "SELECT data FROM player_quests WHERE player_id = $1 AND quest_id = $2"
    if for_update:
        sql += " FOR UPDATE"
    row = await _conn.fetchrow(sql, player_id, quest_id)
    if row is None:
        return None
    return json.loads(row["data"])


async def has_quest_offer(player_id: str, quest_id: str, *, conn: asyncpg.Connection | asyncpg.Pool) -> bool:
    offered = await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM public.quest_offers WHERE player_id = $1 AND quest_id = $2)",
        player_id,
        quest_id,
    )
    return offered is True


async def get_unstarted_quests_by_giver(player_id: str, giver_ids: list[str]) -> list[dict]:
    conn = await db.get_pool()
    rows = await conn.fetch(
        """
        SELECT q.data, offer.quest_id IS NOT NULL AS offered FROM quests q
        LEFT JOIN public.quest_offers offer ON offer.player_id = $1 AND offer.quest_id = q.id
        WHERE (q.data->>'giver' = ANY($2::text[]) OR offer.quest_id IS NOT NULL)
          AND NOT EXISTS (
              SELECT 1 FROM public.player_quests pq WHERE pq.player_id = $1 AND pq.quest_id = q.id
          )
        ORDER BY q.id
        """,
        player_id,
        giver_ids,
    )
    return [{**json.loads(row["data"]), "offered": row["offered"]} for row in rows]


ACTIVE_QUEST = "COALESCE(pq.data->>'status', 'active') = 'active'"
QUEST_PROGRESS_JOIN = "JOIN quests q ON q.id = pq.quest_id"


async def get_active_player_quests(
    player_id: str, *, conn: asyncpg.Connection | asyncpg.Pool | None = None
) -> list[dict]:
    _conn = conn or await db.get_pool()
    rows = await _conn.fetch(
        f"""
        SELECT pq.quest_id, pq.data AS pq_data, q.data AS q_data, pq.updated_at
        FROM player_quests pq {QUEST_PROGRESS_JOIN}
        WHERE pq.player_id = $1 AND {ACTIVE_QUEST}
        """,
        player_id,
    )
    results = []
    for row in rows:
        quest = project_quest(
            json.loads(row["q_data"]), json.loads(row["pq_data"]), player_id=player_id, quest_id=row["quest_id"]
        )
        updated_at = row["updated_at"]
        results.append(
            {
                "quest_id": row["quest_id"],
                "quest_name": quest.get("name", row["quest_id"]),
                "current_stage": quest["current_stage"],
                "stages": quest["stages"],
                "scene_graph": quest.get("scene_graph", []),
                "global_hints": quest.get("global_hints", {}),
                "type": quest.get("type"),
                "updated_at": updated_at.astimezone(UTC).isoformat() if updated_at is not None else None,
            }
        )
    return results


async def get_player_quest_decisions(player_id: str) -> dict[str, dict[str, str]]:
    pool = await db.get_pool()
    rows = await pool.fetch(
        """
        SELECT pq.quest_id, pq.data->'decisions' AS decisions FROM player_quests AS pq
        WHERE pq.player_id = $1 AND pq.data ? 'decisions'
          AND (pq.data->>'status' IS DISTINCT FROM 'completed' OR EXISTS (
              SELECT FROM quests AS q WHERE q.id = pq.quest_id
          ))
        ORDER BY pq.quest_id
        """,
        player_id,
    )
    return {row["quest_id"]: json.loads(row["decisions"]) for row in rows}


async def get_player_flag(
    player_id: str,
    flag: str,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> bool:
    _conn = conn or await db.get_pool()
    row = await _conn.fetchrow(
        "SELECT data->'flags'->>$2 AS val FROM players WHERE player_id = $1",
        player_id,
        flag,
    )
    if row is None or row["val"] is None:
        return False
    return row["val"] == "true"


async def get_player_flag_value(
    player_id: str,
    flag: str,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> bool | str | int | None:
    _conn = conn or await db.get_pool()
    row = await _conn.fetchrow(
        "SELECT data->'flags'->$2 AS val FROM players WHERE player_id = $1",
        player_id,
        flag,
    )
    if row is None or row["val"] is None:
        return None
    return json.loads(row["val"])


async def get_last_session_summary(
    player_id: str,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> dict | None:
    """Return the most recent session summary for a player, or None."""
    _conn = conn or await db.get_pool()
    row = await _conn.fetchrow(
        """
        SELECT data, session_id FROM session_summaries
        WHERE player_id = $1
        ORDER BY created_at DESC
        LIMIT 1
        """,
        player_id,
    )
    if row is None:
        return None
    return {**json.loads(row["data"]), "session_id": row["session_id"]}
