"""Load the chassis used by HP, resource and character creation rules."""

import json
import logging
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Literal

from terrain import TerrainType
from veil_ward import WardDuration, WardDurationKind, WardSource
from weapon_proficiency import parse_weapon_proficiencies
from world_schema import ContentSchemaError, validate_world_row

logger = logging.getLogger("divineruin.archetypes")

HPCategory = Literal["martial", "primal_divine", "arcane_shadow"]
ResourcePattern = Literal["stamina_only", "focus_only", "focus_primary", "split"]
# The archetype's magic source binding (M8). Single source for the primary casters,
# "cross" for Bard; null/absent for pure martials (no magic). "cross" and the spell
# catalog's SpellSource intentionally differ — only single sources index the catalog.
MagicSource = Literal["arcane", "divine", "primal", "cross"]
SpellTier = Literal["cantrip", "minor", "standard", "major", "supreme"]


@dataclass(frozen=True)
class PoolFormula:
    base: int  # 4, 5, 6, or 8
    attribute: str  # "strength", "constitution", etc.
    level_divisor: int  # 1=+level, 2=+level//2, 3=+level//3, 0=flat


@dataclass(frozen=True)
class ResourceConfig:
    pattern: ResourcePattern
    stamina_formula: PoolFormula | None  # None = archetype has no stamina pool
    focus_formula: PoolFormula | None  # None = archetype has no focus pool


@dataclass(frozen=True)
class Chassis:
    id: str
    name: str
    description: str
    card_description: str
    category: str
    primary_attribute: str
    starting_gold: int
    starting_kit: dict[str, dict | None]
    starting_spell_tiers: tuple[str, ...]
    hp_base: int
    hp_growth: int
    hp_category: HPCategory
    resource: ResourceConfig
    save_proficiencies: tuple[str, ...]
    armor_proficiencies: tuple[str, ...]
    weapon_proficiencies: tuple[str, ...]
    skill_options: tuple[str, ...]
    num_skill_choices: int
    magic_source: str | None
    spell_tier_min_levels: dict[str, int]
    veil_ward: WardSource | None

    @property
    def starting_equipment(self) -> dict:
        return {
            slot: None
            if gear is None
            else {"id": gear["item_id"], **deepcopy({key: value for key, value in gear.items() if key != "item_id"})}
            for slot, gear in self.starting_kit.items()
        }


# Module-level runtime-loaded chassis. Populated by load_archetypes() at worker
# startup, or by set_archetypes() in tests.
_archetypes: dict[str, Chassis] = {}
_starter_item_ids: dict[str, str] = {}


def _pool_formula(raw: dict | None) -> PoolFormula | None:
    if raw is None:
        return None
    return PoolFormula(base=int(raw["base"]), attribute=raw["attribute"], level_divisor=int(raw["level_divisor"]))


def _parse_ward_source(archetype_id: str, raw: dict | None) -> WardSource | None:
    if raw is None:
        return None
    clock = raw["duration"]
    context = f"archetypes.json: {archetype_id}: /veil_ward/duration"
    try:
        kind = WardDurationKind(clock["kind"])
    except ValueError as error:
        raise ContentSchemaError(f"{context}/kind: {error}") from error
    try:
        duration = WardDuration(
            kind,
            rounds=int(clock["rounds"]) if "rounds" in clock else None,
            seconds=int(clock["seconds"]) if "seconds" in clock else None,
        )
    except ValueError as error:
        raise ContentSchemaError(f"{context}: {error}") from error
    terrain_focus = raw.get("terrain_focus", {})
    for terrain in terrain_focus:
        try:
            TerrainType(terrain)
        except ValueError as error:
            raise ContentSchemaError(
                f"archetypes.json: {archetype_id}: /veil_ward/terrain_focus/{terrain}: unknown terrain"
            ) from error
    return WardSource(
        min_level=int(raw["min_level"]),
        focus=int(raw["focus"]),
        stamina=int(raw["stamina"]),
        duration=duration,
        natural_terrain_only=raw.get("natural_terrain_only", False),
        terrain_focus={terrain: int(cost) for terrain, cost in terrain_focus.items()},
    )


def parse_archetype_row(archetype_id: str, data: dict) -> Chassis:
    validate_world_row("archetypes", "archetypes.json", archetype_id, data)
    hp = data["hp"]
    resource = data["resource"]
    skills = data["starting_skills"]
    return Chassis(
        id=archetype_id,
        name=data["name"],
        description=data["description"],
        card_description=data["card_description"],
        category=data["category"],
        primary_attribute=data["primary_attribute"],
        starting_gold=int(data["starting_gold"]),
        starting_kit={
            slot: {**gear, "ac_bonus": int(gear["ac_bonus"])} if gear is not None and slot != "main_hand" else gear
            for slot, gear in data["starting_kit"].items()
        },
        starting_spell_tiers=tuple(data["starting_spell_tiers"]),
        hp_base=int(hp["base"]),
        hp_growth=int(hp["growth"]),
        hp_category=hp["category"],
        resource=ResourceConfig(
            pattern=resource["pattern"],
            stamina_formula=_pool_formula(resource["stamina_formula"]),
            focus_formula=_pool_formula(resource["focus_formula"]),
        ),
        save_proficiencies=tuple(data["save_proficiencies"]),
        armor_proficiencies=tuple(data["armor_proficiencies"]),
        weapon_proficiencies=parse_weapon_proficiencies(archetype_id, data["weapon_proficiencies"]),
        skill_options=tuple(skills["options"]),
        num_skill_choices=int(skills["num_choices"]),
        magic_source=data.get("magic_source"),
        spell_tier_min_levels={tier: int(floor) for tier, floor in data["spell_tier_min_levels"].items()},
        veil_ward=_parse_ward_source(archetype_id, data["veil_ward"]),
    )


def set_archetypes(config: dict[str, Chassis]) -> None:
    """Test seam: populate _archetypes directly without going through the DB."""
    aliases = starter_item_aliases({identity: row.starting_kit for identity, row in config.items()})
    _archetypes.clear()
    _archetypes.update(config)
    _starter_item_ids.clear()
    _starter_item_ids.update(aliases)


def starter_item_aliases(kits: Mapping[str, dict[str, dict | None]]) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for identity, kit in sorted(kits.items()):
        for slot, gear in kit.items():
            if gear is None:
                continue
            name, item_id = gear["name"], gear["item_id"]
            previous = aliases.setdefault(name, item_id)
            if previous != item_id:
                raise ContentSchemaError(
                    f"archetypes.json: {identity}: /starting_kit/{slot}/item_id: "
                    f"starter name {name!r} already refers to {previous!r}"
                )
    return aliases


def starter_item_id(name: str | None) -> str | None:
    return _starter_item_ids.get(name) if name is not None else None


def get_archetype_chassis(archetype_id: str) -> Chassis:
    """Return the chassis for an archetype id. Raises ValueError if not loaded."""
    if archetype_id not in _archetypes:
        raise ValueError(f"Unknown archetype: {archetype_id!r}")
    return _archetypes[archetype_id]


def archetype_ids() -> frozenset[str]:
    if not _archetypes:
        raise RuntimeError("archetypes catalog is not loaded")
    return frozenset(_archetypes)


def is_known(archetype_id: str) -> bool:
    """True if ``archetype_id`` is a chassis the loaded registry can actually build from.

    Membership only: with an UNLOADED registry every id reads False. A caller whose
    "unknown" branch skips work must therefore gate on ``is_loaded()`` too, or a startup
    failure turns into every id being silently treated as bad (combat_rewards.distribute_xp).
    """
    return archetype_id in _archetypes


def is_loaded() -> bool:
    """True once the chassis has been populated (startup load or test seam).

    Lets an entry point load once per process and skip redundant DB reads —
    both the async worker AND the LiveKit agent use the chassis (the agent via the
    XP Resolve / update_quest -> calculate_max_hp), so each must load it at startup.
    """
    return bool(_archetypes)


async def load_archetypes() -> None:
    """Load the archetype chassis from the DB into _archetypes.

    Called from async_worker startup. Fails loud if the query errors —
    HP/resource math depends on this map being populated.
    """
    import db

    pool = await db.get_pool()
    rows = await pool.fetch("SELECT id, data FROM archetypes")
    # Build into a local dict first, then swap in one synchronous step. A
    # malformed row fails loud WITHOUT wiping an already-loaded chassis, and the
    # clear+update has no await between it, so a concurrent get_archetype_chassis
    # never observes a half-populated map.
    loaded: dict[str, Chassis] = {}
    for row in rows:
        data = json.loads(row["data"]) if isinstance(row["data"], str) else row["data"]
        loaded[row["id"]] = parse_archetype_row(row["id"], data)
    set_archetypes(loaded)
    logger.info("Loaded %d archetype chassis", len(_archetypes))
