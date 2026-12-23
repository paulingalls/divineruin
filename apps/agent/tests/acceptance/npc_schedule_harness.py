import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import db


@asynccontextmanager
async def npc_schedule_override(npc_id: str, schedule: dict[str, str]) -> AsyncIterator[None]:
    pool = await db.get_pool()
    redis = await db.get_redis()
    key = os.environ.get("CONTENT_CACHE_PREFIX", "") + f"npc:{npc_id}"
    original = await pool.fetchval("SELECT data->'schedule' FROM npcs WHERE id=$1", npc_id)
    assert original is not None
    update = "UPDATE npcs SET data=jsonb_set(data, '{schedule}', $2::jsonb) WHERE id=$1"
    try:
        await pool.execute(update, npc_id, json.dumps(schedule))
        await redis.delete(key)
        yield
    finally:
        await pool.execute(update, npc_id, original)
        await redis.delete(key)
