"""Read present-party exit facts and pinned art for packet projection."""

import json
from collections.abc import Mapping, Sequence

import asyncpg

import db
from exit_policy import ExitFacts
from media_prefetch import order_media

Connection = asyncpg.Connection | asyncpg.Pool
_EXIT_ROWS = """
    SELECT player_id, data->'flags' AS flags, inventory_snapshot(player_id)->'inventory' AS inventory
    FROM players WHERE player_id = ANY($1::text[])
"""


def _exit_facts(rows: list[dict]) -> dict[str, ExitFacts]:
    return {
        row["player_id"]: ExitFacts(
            {key for key, value in (row["flags"] or {}).items() if value is True or value == "true"},
            {item["id"] for item in row["inventory"] if item["slot_info"].get("quantity", 1) > 0},
        )
        for row in rows
    }


async def load_exit_facts(member_ids: Sequence[str]) -> dict[str, ExitFacts]:
    if not member_ids:
        return {}
    pool = await db.get_pool()
    return _exit_facts(
        json.loads(await pool.fetchval(f"SELECT jsonb_agg(r) FROM ({_EXIT_ROWS}) r", member_ids) or "[]")
    )


async def load_media_prefetch(
    location_id: str | None, locations: Mapping[str, dict], member_ids: Sequence[str], *, conn: Connection | None = None
) -> list[str]:
    release = db.pinned_content_release()
    if release is None or not location_id:
        return []
    connection = conn or await db.get_pool()
    row = await connection.fetchrow(
        f"""
        SELECT CASE WHEN json_typeof(catalogs->'location_art.json') = 'array'
                    THEN jsonb_path_query_array((catalogs->'location_art.json')::jsonb, '$[*].id')
               END AS art_ids,
               (SELECT jsonb_agg(r) FROM ({_EXIT_ROWS}) r) AS members
        FROM public.content_releases WHERE id = $2
        """,
        member_ids,
        release,
    )
    if row is None or row["art_ids"] is None:
        raise ValueError(f"Content release {release} has no location art catalog")
    return order_media(
        location_id, locations, set(json.loads(row["art_ids"])), _exit_facts(json.loads(row["members"] or "[]"))
    )
