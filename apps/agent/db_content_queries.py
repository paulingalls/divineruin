"""Cached content lookup queries (locations, NPCs, items, lore, quests, scenes, encounters, training programs, errand templates).

All functions use db._cache_get() / db._cache_set() for Redis caching.
Item lookups can reuse the caller's transaction on a cache miss.
"""

import json
import logging
from datetime import datetime

import asyncpg

import db
from creature_combat_loader import load_creature_enemy as load_creature_enemy
from gathering_state_fields import GATHERING_STATE_KEYS
from item_effects import parse_item_row
from npc_moves import NPCMove, read_moves
from world_schema import validate_world_row

logger = logging.getLogger("divineruin.db")


def _validate_location(location_id: str, data: dict) -> dict:
    validate_world_row("location", "locations.json", location_id, data)
    return data


async def get_location(
    location_id: str,
    *,
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
    uncached_conn: asyncpg.Connection | asyncpg.Pool | None = None,
) -> dict | None:
    cache_key = f"location:{location_id}"
    cached = await db._cache_get(cache_key) if uncached_conn is None else None
    if cached is not None:
        return _validate_location(location_id, json.loads(cached))

    connection = uncached_conn or conn or await db.get_pool()
    row = await connection.fetchrow("SELECT data FROM locations WHERE id = $1", location_id)
    if row is None:
        return None

    data = _validate_location(location_id, json.loads(row["data"]))
    if uncached_conn is None:
        await db._cache_set(cache_key, json.dumps(data))
    return data


async def get_location_terrain(location_id: str) -> str:
    """Read required terrain without a fallback; name the location on malformed content."""
    location = await get_location(location_id)
    if location is None:
        raise ValueError(f"Location {location_id!r} has missing terrain")
    return location["terrain"]


async def get_all_locations(*, conn=None) -> dict[str, dict]:
    """Read the validated location catalog for map packets and resurrection anchors."""
    cache_key = "locations:all"
    cached = await db._cache_get(cache_key)
    if cached is not None and (locations := json.loads(cached)):
        return {location_id: _validate_location(location_id, data) for location_id, data in locations.items()}

    connection = conn or await db.get_pool()
    rows = await connection.fetch("SELECT id, data FROM locations")
    if not rows:
        raise ValueError("Location catalog produced no rows")
    out = {row["id"]: _validate_location(row["id"], json.loads(row["data"])) for row in rows}
    await db._cache_set(cache_key, json.dumps(out))
    return out


async def get_faction(faction_id: str) -> dict | None:
    """Return a faction's content row (incl. reputation_tiers), or None if not found.

    Cache-backed read of the factions table — the stance-gate read seam (story-008):
    combat_init resolves an encounter's stance from the gate faction's reputation_tiers.
    """
    cache_key = f"faction:{faction_id}"
    cached = await db._cache_get(cache_key)
    if cached is not None:
        return json.loads(cached)

    pool = await db.get_pool()
    row = await pool.fetchrow("SELECT data FROM factions WHERE id = $1", faction_id)
    if row is None:
        return None

    data = json.loads(row["data"])
    await db._cache_set(cache_key, json.dumps(data))
    return data


async def get_location_region_type(location_id: str) -> str:
    """Return the region_type for a location ('city', 'wilderness', or 'dungeon').

    Falls back to 'city' if the location is not found.
    """
    from region_types import REGION_CITY

    location = await get_location(location_id)
    if location is None:
        return REGION_CITY
    return location["region_type"]


async def get_npc(npc_id: str, *, conn: asyncpg.Connection | asyncpg.Pool | None = None) -> dict | None:
    cache_key = f"npc:{npc_id}"
    cached = await db._cache_get(cache_key)
    if cached is not None:
        return json.loads(cached)

    connection = conn or await db.get_pool()
    row = await connection.fetchrow("SELECT data FROM npcs WHERE id = $1", npc_id)
    if row is None:
        return None

    data = json.loads(row["data"])
    await db._cache_set(cache_key, json.dumps(data))
    return data


async def get_npc_move(npc_id: str, instant: datetime) -> NPCMove | None:
    return (await read_moves([npc_id], instant, await db.get_pool())).get(npc_id)


async def get_item(item_id: str, *, conn: asyncpg.Connection | None = None) -> dict | None:
    cache_key = f"item:{item_id}"
    cached = await db._cache_get(cache_key)
    if cached is not None:
        return json.loads(cached)

    connection = conn or await db.get_pool()
    row = await connection.fetchrow("SELECT data FROM items WHERE id = $1", item_id)
    if row is None and db.pinned_content_release() is not None:
        # A player can carry gear that only a newer release defines.
        row = await connection.fetchrow("SELECT data FROM public.items WHERE id = $1", item_id)
    if row is None:
        return None

    data = parse_item_row(item_id, json.loads(row["data"]))
    await db._cache_set(cache_key, json.dumps(data))
    return data


async def get_material_definition(material_id: str, *, conn: asyncpg.Connection | None = None) -> dict | None:
    cache_key = f"material_definition:{material_id}"
    cached = await db._cache_get(cache_key)
    if cached is not None:
        return json.loads(cached)

    connection = conn or await db.get_pool()
    row = await connection.fetchrow("SELECT data FROM materials_catalog WHERE id = $1", material_id)
    if row is None:
        return None

    data = json.loads(row["data"])
    validate_world_row("materials_catalog", "materials_catalog.json", material_id, data)
    await db._cache_set(cache_key, json.dumps(data))
    return data


async def search_lore(keyword: str, limit: int = 5) -> list[dict]:
    keyword = keyword[:256]
    # Escape ILIKE metacharacters
    escaped = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    limit = max(1, min(limit, 100))
    pool = await db.get_pool()
    rows = await pool.fetch(
        "SELECT data FROM lore_entries WHERE data::text ILIKE $1 LIMIT $2",
        f"%{escaped}%",
        limit,
    )
    return [json.loads(row["data"]) for row in rows]


async def get_quest(quest_id: str, *, uncached_conn: asyncpg.Connection | None = None) -> dict | None:
    cache_key = f"quest:{quest_id}"
    if uncached_conn is None:
        cached = await db._cache_get(cache_key)
        if cached is not None:
            return json.loads(cached)

    conn = uncached_conn or await db.get_pool()
    row = await conn.fetchrow("SELECT data FROM quests WHERE id = $1", quest_id)
    if row is None:
        return None

    data = json.loads(row["data"])
    if uncached_conn is None:
        await db._cache_set(cache_key, json.dumps(data))
    return data


async def get_scene(scene_id: str, *, conn=None) -> dict | None:
    cache_key = f"scene:{scene_id}"
    cached = await db._cache_get(cache_key)
    if cached is not None:
        return json.loads(cached)

    executor = conn or await db.get_pool()
    row = await executor.fetchrow("SELECT data FROM scenes WHERE id = $1", scene_id)
    if row is None:
        return None

    data = json.loads(row["data"])
    await db._cache_set(cache_key, json.dumps(data))
    return data


async def get_scenes_batch(scene_ids: list[str]) -> dict[str, dict]:
    """Fetch multiple scenes by ID, returning a dict mapping scene_id -> scene data."""
    if not scene_ids:
        return {}
    # Check cache first for each id, collect misses
    result: dict[str, dict] = {}
    missing: list[str] = []
    for sid in scene_ids:
        cached = await db._cache_get(f"scene:{sid}")
        if cached is not None:
            result[sid] = json.loads(cached)
        else:
            missing.append(sid)
    # Batch-fetch misses with single query (mirrors get_npc_dispositions pattern)
    if missing:
        pool = await db.get_pool()
        rows = await pool.fetch("SELECT id, data FROM scenes WHERE id = ANY($1)", missing)
        for row in rows:
            data = json.loads(row["data"])
            result[row["id"]] = data
            await db._cache_set(f"scene:{row['id']}", json.dumps(data))
    return result


async def get_encounter_template(encounter_id: str) -> dict | None:
    cache_key = f"encounter:{encounter_id}"
    cached = await db._cache_get(cache_key)
    if cached is not None:
        return json.loads(cached)

    pool = await db.get_pool()
    row = await pool.fetchrow("SELECT data FROM encounter_templates WHERE id = $1", encounter_id)
    if row is None:
        return None

    data = json.loads(row["data"])
    await db._cache_set(cache_key, json.dumps(data))
    return data


async def get_loot_table(loot_table_id: str) -> dict | None:
    """Resolve a loot table by id from the loot_tables catalog (M4.7 story-002).

    Static content read from the pool + Redis cache (no conn param), mirroring
    get_encounter_template. Enemy pockets use these immutable seeded tables when initializing
    carried items. Returns None for an unknown id."""
    cache_key = f"loot_table:{loot_table_id}"
    cached = await db._cache_get(cache_key)
    payload = cached
    if payload is None:
        pool = await db.get_pool()
        payload = await pool.fetchval("SELECT data FROM loot_tables WHERE id = $1", loot_table_id)
        if payload is None:
            return None
    data = json.loads(payload)
    validate_world_row("loot_tables", "loot_tables.json", loot_table_id, data)
    if cached is None:
        await db._cache_set(cache_key, payload)
    return data


async def get_training_program(program_id: str) -> dict | None:
    cache_key = f"training_program:{program_id}"
    cached = await db._cache_get(cache_key)
    if cached is not None:
        return json.loads(cached)

    pool = await db.get_pool()
    row = await pool.fetchrow("SELECT data FROM training_programs WHERE id = $1", program_id)
    if row is None:
        return None

    data = json.loads(row["data"])
    validate_world_row("training_programs", "training_programs.json", program_id, data)
    await db._cache_set(cache_key, json.dumps(data))
    return data


async def list_training_programs() -> list[dict]:
    cache_key = "training_programs:all"
    cached = await db._cache_get(cache_key)
    if cached is not None:
        return json.loads(cached)

    pool = await db.get_pool()
    rows = await pool.fetch("SELECT id, data FROM training_programs ORDER BY id")
    programs = []
    for row in rows:
        data = json.loads(row["data"])
        validate_world_row("training_programs", "training_programs.json", row["id"], data)
        programs.append(data)
    await db._cache_set(cache_key, json.dumps(programs))
    return programs


async def get_errand_template(errand_type: str) -> dict | None:
    cache_key = f"errand_template:{errand_type}"
    cached = await db._cache_get(cache_key)
    if cached is not None:
        return json.loads(cached)

    pool = await db.get_pool()
    row = await pool.fetchrow("SELECT data FROM errand_templates WHERE id = $1", errand_type)
    if row is None:
        return None

    data = json.loads(row["data"])
    validate_world_row("errand_templates", "errand_templates.json", errand_type, data)
    await db._cache_set(cache_key, json.dumps(data))
    return data


async def list_errand_templates() -> list[dict]:
    cache_key = "errand_templates:all"
    cached = await db._cache_get(cache_key)
    if cached is not None:
        return json.loads(cached)

    pool = await db.get_pool()
    rows = await pool.fetch("SELECT id, data FROM errand_templates ORDER BY id")
    templates = []
    for row in rows:
        data = json.loads(row["data"])
        validate_world_row("errand_templates", "errand_templates.json", row["id"], data)
        templates.append(data)
    await db._cache_set(cache_key, json.dumps(templates))
    return templates


async def get_gathering_nodes_at_location(location_id: str, *, pool=None, conn=None, for_update=False) -> list[dict]:
    """Read mutable node quantities and discovery state directly from the database."""
    connection = conn or pool or await db.get_pool()
    sql = """
        SELECT authored.id, authored.data, live.data AS live_data
        FROM gathering_nodes AS authored
        JOIN public.gathering_nodes AS live ON live.id = authored.id
        WHERE authored.data->>'location_id' = $1 ORDER BY authored.id
    """
    if for_update:
        sql += " FOR UPDATE OF live"
    rows = await connection.fetch(sql, location_id)
    nodes = []
    for row in rows:
        authored = json.loads(row["data"])
        live = json.loads(row["live_data"])
        for key in GATHERING_STATE_KEYS:
            if key in live:
                authored[key] = live[key]
            else:
                authored.pop(key, None)
        nodes.append({"id": row["id"], **authored})
    return nodes
