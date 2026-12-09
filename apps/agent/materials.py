"""Cached material projections for crafting."""

import json
from typing import cast

from world_schema import validate_world_row


def parse_material_row(material_id: str, raw: object) -> dict:
    validate_world_row("materials_catalog", "materials_catalog.json", material_id, raw)
    data = cast(dict, raw)
    return {"id": material_id, "category": data["category"], "tier": int(data["tier"])}


async def get_material(material_id: str) -> dict | None:
    """Return the parsed material for material_id, or None if unknown.

    Caches the PARSED dict (parse-once), mirroring recipes.get_recipe."""
    import db

    cache_key = f"material:{material_id}"
    cached = await db._cache_get(cache_key)
    if cached is not None:
        return json.loads(cached)

    pool = await db.get_pool()
    row = await pool.fetchrow("SELECT data FROM materials_catalog WHERE id = $1", material_id)
    if row is None:
        return None

    material = parse_material_row(material_id, json.loads(row["data"]))
    await db._cache_set(cache_key, json.dumps(material))
    return material


async def list_materials() -> list[dict]:
    """Return all parsed materials, cached under materials:all."""
    import db

    cache_key = "materials:all"
    cached = await db._cache_get(cache_key)
    if cached is not None:
        return json.loads(cached)

    pool = await db.get_pool()
    rows = await pool.fetch("SELECT id, data FROM materials_catalog ORDER BY id")
    parsed = [parse_material_row(r["id"], json.loads(r["data"])) for r in rows]
    await db._cache_set(cache_key, json.dumps(parsed))
    return parsed


async def get_materials_catalog() -> dict[str, dict]:
    """Return the {material_id: {id, category, tier}} map consumed by the pre-flight
    materials gate + the craft-consume allocator."""
    return {m["id"]: m for m in await list_materials()}
