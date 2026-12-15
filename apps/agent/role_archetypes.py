"""Load NPC role templates and instantiate them with per-NPC overrides."""

import json
import logging
from collections.abc import Collection
from dataclasses import asdict, dataclass
from typing import Literal

from catalog_parse import ATTRIBUTE_KEYS
from world_schema import validate_world_row

logger = logging.getLogger("divineruin.role_archetypes")


@dataclass(frozen=True)
class CombatAction:
    name: str
    damage: str
    damage_type: str
    properties: tuple[str, ...]
    effect: str | None = None


@dataclass(frozen=True)
class CombatStats:
    level: int
    hp: int
    ac: int
    attributes: dict[str, int]
    action_pool: tuple[CombatAction, ...]
    save_proficiencies: tuple[str, ...] = ()
    passives: tuple[str, ...] = ()
    actives: tuple[str, ...] = ()


@dataclass(frozen=True)
class CombatVariant:
    name: str
    level: int
    hp: int | None = None
    ac: int | None = None
    action_pool: tuple[CombatAction, ...] = ()
    passives: tuple[str, ...] = ()
    actives: tuple[str, ...] = ()
    notes: str | None = None


@dataclass(frozen=True)
class ArchetypeService:
    name: str
    cost: int | float | dict[str, int | float]
    cost_unit: str
    time_to_complete: str | None = None
    requirements: dict[str, str] | None = None
    description: str | None = None


@dataclass(frozen=True)
class RoleArchetype:
    id: str
    name: str
    voice_id: str
    role_type: str
    default_disposition: str
    personality_traits: tuple[str, ...]
    knowledge_domains: tuple[str, ...]
    services: tuple[ArchetypeService, ...]
    inventory_pool: str | None
    price_modifier: float
    combat_stats: CombatStats | None
    combat_variants: tuple[CombatVariant, ...] = ()


_role_archetypes: dict[str, RoleArchetype] = {}

# Canonical 5-tier disposition ladder — the single Python SSOT (mirrors the TS
# DISPOSITION_VALUES home in role_archetype.ts). npcs.py and tool_support.py import
# this (ladder, index, and rank) so a tier or ranking change touches one place, not three.
DISPOSITIONS = ("hostile", "unfriendly", "neutral", "friendly", "trusted")
DISPOSITION_INDEX = {name: i for i, name in enumerate(DISPOSITIONS)}


def disposition_rank(disposition: str) -> int:
    """Rank `disposition` on the ladder (0=hostile … 4=trusted) — the single ranking SSOT.

    Lowercases and defaults an off-ladder value to neutral: the shared UNTRUSTED-input
    contract for knowledge-gating (tool_support.filter_knowledge) and disposition mutation
    (shift_disposition off_ladder='neutral'), so hand-corrupted npc_dispositions never 500
    live narration. Pricing deliberately fail-louds on an unknown tier instead
    (workspace.compute_rental_price, decision unknown-disposition-contract).
    """
    return DISPOSITION_INDEX.get(disposition.lower(), DISPOSITION_INDEX["neutral"])


def shift_disposition(base: str, delta: int, *, off_ladder: Literal["raise", "neutral"] = "raise") -> str:
    """Move `base` along the DISPOSITIONS ladder by `delta`, clamped to its ends.

    A positive delta is friendlier, negative more hostile; the result never falls off the
    5-tier ladder (so it stays a valid disposition). The single ladder-clamp SSOT — settlement
    generation, social resolution, quest world-effects, and session npc mutations all share it
    instead of copying the arithmetic.

    `off_ladder` sets the contract when `base` isn't a canonical disposition (decision
    unknown-disposition-contract — off-ladder handling is deliberately per-boundary, not
    uniform; a naive collapse to one behavior was reverted in story-002):

    - ``"raise"`` (default): fail loud (ValueError) — for TRUSTED inputs (validated content,
      already-resolved dispositions) where an off-ladder value is a real bug worth surfacing.
    - ``"neutral"``: treat `base` as neutral (case-insensitively) — for UNTRUSTED live-DB
      inputs (quest/session npc-disposition mutations) where hand-corrupted npc_dispositions
      must never 500 live narration.
    """
    if off_ladder == "neutral":
        idx = disposition_rank(base)
    elif base in DISPOSITION_INDEX:
        idx = DISPOSITION_INDEX[base]
    else:
        raise ValueError(f"{base!r} is not a canonical disposition {DISPOSITIONS}")
    return DISPOSITIONS[max(0, min(len(DISPOSITIONS) - 1, idx + delta))]


def _combat_action(raw: dict) -> CombatAction:
    return CombatAction(
        name=raw["name"],
        damage=raw["damage"],
        damage_type=raw["damage_type"],
        properties=tuple(raw["properties"]),
        effect=raw.get("effect"),
    )


def _combat_stats(raw: dict | None) -> CombatStats | None:
    if raw is None:
        return None
    return CombatStats(
        level=int(raw["level"]),
        hp=int(raw["hp"]),
        ac=int(raw["ac"]),
        attributes={key: int(raw["attributes"][key]) for key in ATTRIBUTE_KEYS},
        action_pool=tuple(_combat_action(action) for action in raw["action_pool"]),
        save_proficiencies=tuple(raw.get("save_proficiencies", [])),
        passives=tuple(raw.get("passives", [])),
        actives=tuple(raw.get("actives", [])),
    )


def _combat_variant(raw: dict) -> CombatVariant:
    return CombatVariant(
        name=raw["name"],
        level=int(raw["level"]),
        hp=None if raw.get("hp") is None else int(raw["hp"]),
        ac=None if raw.get("ac") is None else int(raw["ac"]),
        action_pool=tuple(_combat_action(action) for action in raw.get("action_pool", [])),
        passives=tuple(raw.get("passives", [])),
        actives=tuple(raw.get("actives", [])),
        notes=raw.get("notes"),
    )


def _service(raw: dict) -> ArchetypeService:
    cost = raw["cost"]
    return ArchetypeService(
        name=raw["name"],
        cost={"min": float(cost["min"]), "max": float(cost["max"])} if isinstance(cost, dict) else float(cost),
        cost_unit=raw["cost_unit"],
        time_to_complete=raw.get("time_to_complete"),
        requirements=raw.get("requirements"),
        description=raw.get("description"),
    )


def parse_role_archetype_row(archetype_id: str, data: dict) -> RoleArchetype:
    validate_world_row("role_archetypes", "role_archetypes.json", archetype_id, data)
    return RoleArchetype(
        id=archetype_id,
        name=data["name"],
        voice_id=data["voice_id"],
        role_type=data["role_type"],
        default_disposition=data["default_disposition"],
        personality_traits=tuple(data["personality_traits"]),
        knowledge_domains=tuple(data["knowledge_domains"]),
        services=tuple(_service(service) for service in data["services"]),
        inventory_pool=data["inventory_pool"],
        price_modifier=float(data["price_modifier"]),
        combat_stats=_combat_stats(data["combat_stats"]),
        combat_variants=tuple(_combat_variant(variant) for variant in data.get("combat_variants", [])),
    )


def set_role_archetypes(config: dict[str, RoleArchetype]) -> None:
    """Test seam: populate _role_archetypes directly without going through the DB."""
    _role_archetypes.clear()
    _role_archetypes.update(config)


def get_role_archetype(role: str) -> RoleArchetype:
    """Return the archetype for a role id. Raises ValueError if not loaded/unknown."""
    if role not in _role_archetypes:
        raise ValueError(f"Unknown role archetype: {role!r}")
    return _role_archetypes[role]


def is_loaded() -> bool:
    """True once the catalog has been populated (startup load or test seam)."""
    return bool(_role_archetypes)


def _jsonable(value: object) -> object:
    """Recursively normalize a structure to JSON shapes (tuple -> list).

    asdict() preserves the dataclasses' immutable tuple fields as tuples; content
    NPCs (npcs.json) and combat_init.py expect list-shaped action_pool/services,
    so the emitted stat block normalizes tuples to lists.
    """
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    return value


def create_npc_from_archetype(role: str, overrides: dict | None = None) -> dict:
    """Build a complete NPC stat-block dict from a role archetype template.

    Sources combat/economy/disposition/knowledge from the archetype and shallow-merges
    `overrides` ON TOP (overrides win; they supply per-NPC identity fields like id, name,
    species, knowledge, schedule, faction, voice_id). combat_stats/services/combat_variants
    are emitted as plain dicts (via asdict) so combat_init.py and the content consumers read
    them like a npcs.json row. Raises ValueError for an unknown role.

    Shallow merge is intentional for M6.1: a per-NPC override of combat_stats replaces the
    whole block. A future deep/partial-override need (M6.2) can layer on top.
    """
    archetype = get_role_archetype(role)
    stat_block: dict = {
        "role_archetype": archetype.id,
        "voice_id": archetype.voice_id,
        "default_disposition": archetype.default_disposition,
        "inventory_pool": archetype.inventory_pool,
        "price_modifier": archetype.price_modifier,
        "services": [asdict(s) for s in archetype.services],
        "knowledge_domains": list(archetype.knowledge_domains),
        "combat_stats": asdict(archetype.combat_stats) if archetype.combat_stats else None,
        "combat_variants": [asdict(v) for v in archetype.combat_variants],
    }
    if overrides:
        stat_block.update(overrides)
    return _jsonable(stat_block)  # type: ignore[return-value]


def validate_role_pool_binding(role_id: str, inventory_pool: str | None, pool_ids: Collection[str]) -> None:
    if inventory_pool is not None and inventory_pool not in pool_ids:
        raise ValueError(f"role_archetypes[{role_id}].inventory_pool references unknown pool {inventory_pool!r}")


async def load_role_archetypes() -> None:
    """Load the role archetype catalog from the DB into _role_archetypes.

    Called at agent + async-worker startup beside load_ability_variants(). Fails loud if the
    query or a row errors. Builds a local dict then swaps in one synchronous step (no await
    between), so a malformed row fails loud WITHOUT wiping an already-loaded map and a
    concurrent get_role_archetype never observes a half-populated map.
    """
    import db

    pool = await db.get_pool()
    rows = await pool.fetch("""
        SELECT role.id, role.data, inventory.id AS pool_id
        FROM role_archetypes AS role
        LEFT JOIN inventory_pools AS inventory ON inventory.id = role.data->>'inventory_pool'
    """)
    pool_ids = {row["pool_id"] for row in rows if row["pool_id"] is not None}
    loaded: dict[str, RoleArchetype] = {}
    for row in rows:
        data = json.loads(row["data"]) if isinstance(row["data"], str) else row["data"]
        role = parse_role_archetype_row(row["id"], data)
        validate_role_pool_binding(role.id, role.inventory_pool, pool_ids)
        loaded[role.id] = role
    _role_archetypes.clear()
    _role_archetypes.update(loaded)
    logger.info("Loaded %d role archetypes", len(_role_archetypes))
