"""Read the NPCs whose schedules place them on the current stage."""

import json

import asyncpg

import traveling_merchant


async def npcs_at_location(location_id: str, conn: asyncpg.Connection | asyncpg.Pool) -> list[dict]:
    rows = await conn.fetch(
        """
        SELECT id, data FROM npcs
        WHERE EXISTS (
            SELECT 1 FROM jsonb_each_text(data->'schedule') AS s(k, v)
            WHERE v = $1
        )
        """,
        location_id,
    )
    instant = traveling_merchant.now()
    present = []
    for row in rows:
        npc_id = row["id"]
        npc = json.loads(row["data"])
        itinerary = traveling_merchant.parse_itinerary(npc_id, npc)
        if itinerary is not None:
            slot = traveling_merchant.opening(npc_id, itinerary, instant)
            if not traveling_merchant.is_present(itinerary, slot, location_id, instant):
                continue
        present.append({"id": npc_id, **npc})
    return present
