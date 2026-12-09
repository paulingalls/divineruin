"""Selection and cached reads from the seeded crafting quality tables."""

import json
import logging
import random
from typing import cast

from world_schema import validate_world_row

logger = logging.getLogger("divineruin.quality_outcomes")

# Bands that draw from a table. Success/Failure draw nothing; an unknown band is a
# caller bug (the resolver only ever passes a canonical band) and fails loud.
_BONUS_BAND = "exceptional"
_FLAW_BAND = "partial"
_NO_DRAW_BANDS = {"success", "failure"}


def parse_quality_outcome_row(category_id: str, raw: object) -> dict:
    validate_world_row("quality_outcomes", "quality_outcomes.json", category_id, raw)
    data = cast(dict, raw)
    return {
        "id": category_id,
        "bonus_properties": [
            {field: entry[field] for field in ("id", "name", "description")} for entry in data["bonus_properties"]
        ],
        "flaws": [{field: entry[field] for field in ("id", "name", "description")} for entry in data["flaws"]],
    }


def apply_quality_outcome(band: str, category_tables: dict, *, rng: random.Random) -> dict | None:
    """Select the quality property for a resolved crafting band.

    Pure: takes the already-derived band (not the roll margin — the resolver owns
    the thresholds) and the parsed category tables, draws deterministically from
    `rng`. Exceptional -> a bonus_property; Partial -> a flaw; Success/Failure ->
    None. An unknown band is a caller bug and fails loud.
    """
    if band == _BONUS_BAND:
        return rng.choice(category_tables["bonus_properties"])
    if band == _FLAW_BAND:
        return rng.choice(category_tables["flaws"])
    if band in _NO_DRAW_BANDS:
        return None
    raise ValueError(f"apply_quality_outcome got unexpected band {band!r}")


async def get_quality_outcomes(category: str) -> dict | None:
    """Return the parsed bonus/flaw tables for a crafting category, or None.

    Caches the PARSED dict (parse-once) under quality_outcome:<category>, mirroring
    get_recipe. Round-trips cleanly through json (parser emits only str/list/dict).
    """
    import db

    cache_key = f"quality_outcome:{category}"
    cached = await db._cache_get(cache_key)
    if cached is not None:
        return json.loads(cached)

    pool = await db.get_pool()
    row = await pool.fetchrow("SELECT data FROM quality_outcomes WHERE id = $1", category)
    if row is None:
        return None

    parsed = parse_quality_outcome_row(category, json.loads(row["data"]))
    await db._cache_set(cache_key, json.dumps(parsed))
    return parsed
