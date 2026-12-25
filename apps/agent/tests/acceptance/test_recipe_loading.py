# proof-family: inventory-crafting
"""Use real seeded rows so the Python parser sees the content stored by the other language."""

from __future__ import annotations

import json
import re
from uuid import uuid4

import pytest
from pack_files import pack_file

import db
import recipes

_CONTENT_RECIPES = pack_file("recipes.json")


def _seeded_recipe_ids() -> list[str]:
    raw = json.loads(_CONTENT_RECIPES.read_text())
    rows = raw if isinstance(raw, list) else raw.get("recipes", raw)
    return [r["id"] for r in rows]


async def test_list_recipes_loads_all_seeded(reset_db_pool: str) -> None:
    expected_ids = _seeded_recipe_ids()

    loaded = await recipes.list_recipes()

    assert len(loaded) == len(expected_ids)
    assert {r["id"] for r in loaded} == set(expected_ids)
    sample = loaded[0]
    assert set(sample) == {
        "id",
        "name",
        "category",
        "tier",
        "materials",
        "optional_materials",
        "tainted_materials",
        "workspace_required",
        "crafting_dc",
        "crafting_npc_id",
        "time",
        "duration_min_seconds",
        "duration_max_seconds",
        "output_item",
        "output_quantity",
        "study_cost",
        "discovery_sources",
        "narration_cues",
    }


async def test_get_recipe_loads_a_known_recipe(reset_db_pool: str) -> None:
    known_id = _seeded_recipe_ids()[0]

    recipe = await recipes.get_recipe(known_id)
    assert recipe is not None
    assert recipe["id"] == known_id
    assert recipe["category"] in {"weapon", "armor", "consumable", "tool", "enchantment", "ammunition"}

    assert await recipes.get_recipe("no_such_recipe_xyz") is None


@pytest.mark.parametrize("reader", ["get_recipe", "list_recipes"])
async def test_recipe_readers_reject_reversed_duration(
    reset_db_pool: str, monkeypatch: pytest.MonkeyPatch, reader: str
) -> None:
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", f"reversed_recipe_duration:{uuid4().hex}:")
    recipe_id = _seeded_recipe_ids()[0]
    pool = await db.get_pool()
    original = await pool.fetchval("SELECT data FROM recipes WHERE id = $1", recipe_id)
    data = json.loads(original)
    data["duration_min_seconds"], data["duration_max_seconds"] = 1800, 900
    await pool.execute("UPDATE recipes SET data = $2 WHERE id = $1", recipe_id, json.dumps(data))
    try:
        with pytest.raises(ValueError, match=rf"{re.escape(recipe_id)}.*duration_max_seconds.*duration_min_seconds"):
            if reader == "get_recipe":
                await recipes.get_recipe(recipe_id)
            else:
                await recipes.list_recipes()
    finally:
        await pool.execute("UPDATE recipes SET data = $2 WHERE id = $1", recipe_id, original)
