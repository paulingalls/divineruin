"""Database-loaded population templates for settlement generation."""

import json
import logging

from world_schema import validate_world_row

logger = logging.getLogger("divineruin.settlement_templates")

_tiers: dict[str, dict] = {}
_personalities: dict[str, dict] = {}
_name_pools: dict[str, dict] = {}


def parse_settlement_template_row(row_id: str, data: dict) -> dict:
    validate_world_row("settlement_templates", "settlement_templates.json", row_id, data)
    if data["kind"] == "personality":
        return {
            **data,
            "role_frequency_modifiers": {role: int(delta) for role, delta in data["role_frequency_modifiers"].items()},
            "disposition_modifiers": {role: int(delta) for role, delta in data["disposition_modifiers"].items()},
        }
    if data["kind"] != "tier":
        return data
    counts = {}
    for role_id, bounds in data["role_counts"].items():
        lower, upper = int(bounds["min"]), int(bounds["max"])
        if lower > upper:
            raise ValueError(f"{row_id}.role_counts[{role_id}] invalid range min={lower} max={upper}")
        counts[role_id] = {**bounds, "min": lower, "max": upper}
    return {**data, "role_counts": counts}


def set_settlement_templates(
    tiers: dict[str, dict], personalities: dict[str, dict], name_pools: dict[str, dict]
) -> None:
    """Test seam: populate the catalog directly without going through the DB."""
    _tiers.clear()
    _tiers.update(tiers)
    _personalities.clear()
    _personalities.update(personalities)
    _name_pools.clear()
    _name_pools.update(name_pools)


def get_settlement_tier(size: str) -> dict:
    """Return the tier template for a SettlementSize, or raise if unknown."""
    try:
        return _tiers[size]
    except KeyError as e:
        raise ValueError(f"unknown settlement tier {size!r}") from e


def get_settlement_personality(trait: str) -> dict:
    """Return the personality template for a trait, or raise if unknown."""
    try:
        return _personalities[trait]
    except KeyError as e:
        raise ValueError(f"unknown settlement personality {trait!r}") from e


def get_settlement_name_pool(pool_id: str = "default_names") -> dict:
    """Return a generated-NPC name pool, or raise if unknown."""
    try:
        return _name_pools[pool_id]
    except KeyError as e:
        raise ValueError(f"unknown settlement name pool {pool_id!r}") from e


def is_loaded() -> bool:
    """True once every catalog kind has been populated (startup load or seam)."""
    return bool(_tiers) and bool(_personalities) and bool(_name_pools)


async def load_settlement_templates() -> None:
    """Load the settlement-template catalog from the DB into _tiers / _personalities.

    Called at agent startup beside load_role_archetypes(). Fails loud if the query or a
    row errors. Builds local dicts then swaps in one synchronous step (no await between),
    so a malformed row fails loud WITHOUT wiping an already-loaded catalog.
    """
    import db

    pool = await db.get_pool()
    rows = await pool.fetch("SELECT id, data FROM settlement_templates")
    tiers: dict[str, dict] = {}
    personalities: dict[str, dict] = {}
    name_pools: dict[str, dict] = {}
    catalogs = {"tier": tiers, "personality": personalities, "name_pool": name_pools}
    for row in rows:
        data = json.loads(row["data"]) if isinstance(row["data"], str) else row["data"]
        parsed = parse_settlement_template_row(row["id"], data)
        catalogs[data["kind"]][row["id"]] = parsed
    _tiers.clear()
    _tiers.update(tiers)
    _personalities.clear()
    _personalities.update(personalities)
    _name_pools.clear()
    _name_pools.update(name_pools)
    logger.info(
        "Loaded %d settlement tiers + %d personalities + %d name pools",
        len(_tiers),
        len(_personalities),
        len(_name_pools),
    )
