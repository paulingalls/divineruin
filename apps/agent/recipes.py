"""Cached recipe catalog accessors."""

import json
import logging
from typing import cast

import asyncpg

from world_schema import validate_world_row

logger = logging.getLogger("divineruin.recipes")


def _project_material(data: dict) -> dict:
    return {
        "material_id": data["material_id"],
        "quantity": int(data["quantity"]),
        "tier_minimum": int(data["tier_minimum"]),
        "substitutable": data["substitutable"],
    }


def parse_recipe_row(recipe_id: str, raw: object) -> dict:
    validate_world_row("recipes", "recipes.json", recipe_id, raw)
    data = cast(dict, raw)
    min_seconds = int(data["duration_min_seconds"])
    max_seconds = int(data["duration_max_seconds"])
    if max_seconds < min_seconds:
        raise ValueError(f"Recipe {recipe_id}: duration_max_seconds must be at least duration_min_seconds")
    return {
        "id": recipe_id,
        "name": data["name"],
        "category": data["category"],
        "tier": data["tier"],
        "materials": [_project_material(row) for row in data["materials"]],
        "optional_materials": [_project_material(row) for row in data["optional_materials"]],
        "tainted_materials": data["tainted_materials"],
        "workspace_required": data["workspace_required"],
        "crafting_dc": int(data["crafting_dc"]),
        "crafting_npc_id": data["crafting_npc_id"],
        "time": data["time"],
        "duration_min_seconds": min_seconds,
        "duration_max_seconds": max_seconds,
        "output_item": data["output_item"],
        "output_quantity": int(data["output_quantity"]),
        "study_cost": int(data["study_cost"]),
        "discovery_sources": data["discovery_sources"],
        "narration_cues": data["narration_cues"],
        **({"retired": data["retired"]} if "retired" in data else {}),
    }


async def require_crafting_npc(npc_id: str | None, source: str, *, conn: asyncpg.Connection | None = None) -> None:
    """Require the exact NPC in seeded content, even if the persona is cached."""
    import db

    connection = conn if conn is not None else await db.get_pool()
    if not await connection.fetchval("SELECT 1 FROM npcs WHERE id = $1", npc_id):
        raise ValueError(f"{source}: crafting narrator {npc_id!r} is missing from seeded NPCs")


async def get_recipe(recipe_id: str) -> dict | None:
    """Return the parsed recipe for recipe_id, or None if unknown.

    Caches the PARSED dict (parse-once), an intentional departure from the raw
    json caching in db_content_queries — recipes are validated at the boundary,
    so the cache holds the already-validated shape. Round-trips cleanly through
    json since the parser emits only plain dict/list/str/int/bool.
    """
    import db

    cache_key = f"recipe:{recipe_id}"
    cached = await db._cache_get(cache_key)
    if cached is not None:
        return json.loads(cached)

    pool = await db.get_pool()
    row = await pool.fetchrow("SELECT data FROM recipes WHERE id = $1", recipe_id)
    if row is None:
        return None

    recipe = parse_recipe_row(recipe_id, json.loads(row["data"]))
    await db._cache_set(cache_key, json.dumps(recipe))
    return recipe


async def list_recipes() -> list[dict]:
    """Return all parsed recipes, cached under recipes:all."""
    import db

    cache_key = "recipes:all"
    cached = await db._cache_get(cache_key)
    if cached is not None:
        return json.loads(cached)

    pool = await db.get_pool()
    rows = await pool.fetch("SELECT id, data FROM recipes ORDER BY id")
    parsed = [parse_recipe_row(r["id"], json.loads(r["data"])) for r in rows]
    await db._cache_set(cache_key, json.dumps(parsed))
    return parsed
