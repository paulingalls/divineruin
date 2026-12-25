"""Install temporary authored rows through the session event loader."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

import db
import event_rows


def authored_event(location: str, description: str, **overrides) -> dict:
    return {
        "id": f"event_{uuid4().hex}",
        "name": description,
        "type": "scripted",
        "scope": "per_player",
        "once": True,
        "trigger": {"moments": ["place_entered"], "location_id": location},
        "description": description,
        "dm_instructions": {"mood": "quiet", "key_beats": []},
        "world_effects": [],
        **overrides,
    }


@asynccontextmanager
async def install_events(*rows: dict) -> AsyncIterator[None]:
    pool = await db.get_pool()
    ids = [row["id"] for row in rows]
    await pool.executemany(
        "INSERT INTO public.events (id, data) VALUES ($1, $2::jsonb)",
        [(row["id"], json.dumps(row)) for row in rows],
    )
    try:
        await event_rows.load_event_rows()
        yield
    finally:
        await pool.execute("DELETE FROM public.event_occurrences WHERE event_id = ANY($1)", ids)
        await pool.execute("DELETE FROM public.events WHERE id = ANY($1)", ids)
        await event_rows.load_event_rows()
