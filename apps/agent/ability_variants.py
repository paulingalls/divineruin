"""Load authored replacements for an elective ability's cost, effect and narration."""

import json
import logging
from dataclasses import dataclass

from abilities import Cost, authored_cost
from world_schema import validate_world_row

logger = logging.getLogger("divineruin.ability_variants")


@dataclass(frozen=True)
class AbilityVariant:
    id: str
    ability_id: str
    mentor_id: str
    cost: Cost
    effect: str
    narration_cue: str
    cultural_attribution: str


# Module-level runtime-loaded variants, keyed by variant id. Populated by
# load_ability_variants() at startup, or by set_ability_variants() in tests.
_ability_variants: dict[str, AbilityVariant] = {}


def parse_ability_variant_row(variant_id: str, data: dict) -> AbilityVariant:
    validate_world_row("mentor_variants", "mentor_variants.json", variant_id, data)
    return AbilityVariant(
        id=variant_id,
        ability_id=data["ability_id"],
        mentor_id=data["mentor_id"],
        cost=authored_cost(data["cost"]),
        effect=data["effect"],
        narration_cue=data["narration_cue"],
        cultural_attribution=data["cultural_attribution"],
    )


def set_ability_variants(config: dict[str, AbilityVariant]) -> None:
    """Test seam: populate _ability_variants directly without going through the DB."""
    _ability_variants.clear()
    _ability_variants.update(config)


def get_ability_variant(variant_id: str) -> AbilityVariant:
    """Return the variant for an id. Raises ValueError if not loaded/unknown."""
    if variant_id not in _ability_variants:
        raise ValueError(f"Unknown mentor variant: {variant_id!r}")
    return _ability_variants[variant_id]


def get_variant(ability_id: str, variant_id: str) -> AbilityVariant:
    """Return the variant identified by (ability_id, variant_id), fail-loud.

    The contracted accessor for the activation path (story-003): it validates the
    variant exists AND belongs to the named base ability, so a stored active
    variant id that doesn't match the ability fails loud rather than overriding
    the wrong technique.
    """
    variant = get_ability_variant(variant_id)
    if variant.ability_id != ability_id:
        raise ValueError(f"Mentor variant {variant_id!r} belongs to {variant.ability_id!r}, not {ability_id!r}")
    return variant


def get_variants_for_ability(ability_id: str) -> tuple[AbilityVariant, ...]:
    """Return all loaded variants for a base ability, in load order.

    Empty tuple when the ability has none loaded (e.g. an unknown id), the
    ability-keyed analogue of spells.get_spells_by_source.
    """
    return tuple(v for v in _ability_variants.values() if v.ability_id == ability_id)


def is_loaded() -> bool:
    """True once the variants have been populated (startup load or test seam)."""
    return bool(_ability_variants)


async def load_ability_variants() -> None:
    """Load the mentor variant catalog from the DB into _ability_variants.

    Called at agent + async-worker startup beside load_spells(). Fails loud if the
    query or a row errors. Builds a local dict then swaps in one synchronous step
    (no await between), so a malformed row fails loud WITHOUT wiping an
    already-loaded map and a concurrent get_variant never observes a
    half-populated map.
    """
    import db

    pool = await db.get_pool()
    rows = await pool.fetch("SELECT id, data FROM mentor_variants")
    loaded: dict[str, AbilityVariant] = {}
    for row in rows:
        data = json.loads(row["data"]) if isinstance(row["data"], str) else row["data"]
        loaded[row["id"]] = parse_ability_variant_row(row["id"], data)
    _ability_variants.clear()
    _ability_variants.update(loaded)
    logger.info("Loaded %d mentor variants", len(_ability_variants))
