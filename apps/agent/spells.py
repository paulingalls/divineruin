"""Load the casting catalog and expose spell projections by ID or magic source."""

import json
import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, fields
from typing import TYPE_CHECKING, Literal, cast

import ability_registry
import conditions
from combat_spell_profile import HealProfile, ItemCreationProfile, SaveConditionProfile, damage_profile, recipient_spec
from creature_schema import CATEGORIES
from world_schema import ContentSchemaError, schema_enum, validate_world_row

if TYPE_CHECKING:
    from abilities import Ability, ReactionWindow  # type-only: abilities.py imports spells, so never import at runtime

logger = logging.getLogger("divineruin.spells")

SpellSource = Literal["arcane", "divine", "primal"]
SpellTier = Literal["cantrip", "minor", "standard", "major", "supreme"]

SPELL_SOUND_KEYS = frozenset(schema_enum("spells.schema.json", "properties", "sound_id"))


@dataclass(frozen=True)
class Spell:
    id: str
    name: str
    source: SpellSource
    spell_tier: SpellTier
    focus_cost: int
    mechanics: str
    narration_cue: str
    verbal: bool
    hostile: bool
    voice_class: str
    resonance_by_source: dict[str, int] = field(default_factory=dict)
    audio_cue: str = ""
    concentration: bool = False
    concentration_duration_seconds: int | None = None
    applies_condition: str | None = None
    max_targets: int | None = None
    sound_id: str = ""
    combat_aid: bool = False
    healing: bool = False
    combat_damage: dict | None = None
    save_condition: SaveConditionProfile | None = None
    heal: HealProfile | None = None
    creates_item: ItemCreationProfile | None = None
    ability_profiles: dict[str, object] = field(default_factory=dict)
    reaction_window: ReactionWindow | None = None


_SPELL_FIELDS = frozenset(f.name for f in fields(Spell)) - {"ability_profiles"}


# Module-level runtime-loaded spells, keyed by spell id. Populated by load_spells()
# at startup, or by set_spells() in tests.
_spells: dict[str, Spell] = {}


def parse_spell_row(spell_id: str, data: dict) -> Spell:
    validate_world_row("spells", "spells.json", spell_id, data)
    if data["id"] != spell_id:
        raise ContentSchemaError(f"spells.json: {spell_id}: /id: does not match the catalog key")
    ctx = f"spell {spell_id!r}"
    applies_condition = data.get("applies_condition")
    if applies_condition is not None:
        conditions.assert_known_condition(applies_condition, ctx)
    save_condition = data.get("save_condition")
    if save_condition is not None:
        save_condition = dict(save_condition)
        if save_condition["condition"] not in conditions.CONDITION_CATALOG:
            raise ValueError(f"{ctx} save_condition.condition must name a known condition")
        if "target_category" in save_condition and save_condition["target_category"] not in CATEGORIES:
            raise ValueError(f"{ctx} save_condition.target_category must name a known category")
        if "hp_ceiling" in save_condition:
            save_condition["hp_ceiling"] = int(save_condition["hp_ceiling"])
    heal = data.get("heal")
    if heal is not None:
        heal = dict(heal)
        if "regeneration_rounds" in heal:
            heal["regeneration_rounds"] = int(heal["regeneration_rounds"])
    item = data.get("creates_item")
    max_targets = data.get("max_targets")
    concentration = data["concentration"]
    registration = ability_registry.spell_profile_owner(spell_id)
    profiles = {}
    for key in data.keys() - _SPELL_FIELDS:
        if registration is None or registration.key != key:
            raise ContentSchemaError(f"spells.json: {spell_id}: /{key}: no registered spell profile")
        profiles[key] = registration.parse_profile(spell_id, data[key])
    return Spell(
        id=spell_id,
        name=data["name"],
        source=data["source"],
        spell_tier=data["spell_tier"],
        focus_cost=int(data["focus_cost"]),
        mechanics=data["mechanics"],
        narration_cue=data["narration_cue"],
        voice_class=data["voice_class"],
        verbal=data["verbal"],
        hostile=data["hostile"],
        combat_aid=data["combat_aid"],
        healing=data["healing"],
        resonance_by_source={key: int(value) for key, value in data["resonance_by_source"].items()},
        audio_cue=data["audio_cue"],
        concentration=concentration,
        concentration_duration_seconds=int(data["concentration_duration_seconds"]) if concentration else None,
        applies_condition=applies_condition,
        max_targets=int(max_targets) if max_targets is not None else None,
        sound_id=data["sound_id"],
        combat_damage=damage_profile(data.get("combat_damage")),
        heal=cast(HealProfile | None, heal),
        save_condition=cast(SaveConditionProfile | None, save_condition),
        creates_item={"item_id": item["item_id"], "quantity": int(item["quantity"])} if item is not None else None,
        ability_profiles=profiles,
        reaction_window=cast("ReactionWindow | None", data.get("reaction_window")),
    )


def validate_target_count(spell: "Spell | Ability", target_ids: list[str]) -> None:
    """Fail loud when a multi-target cast names more allies than the spell/ability allows (M4.8
    story-007; widened to abilities in story-016 — both carry .id/.name/.max_targets).

    The single cap SSOT: no-op when the action has no ``max_targets`` (unbounded/single-target).
    Raises ValueError (callers at the tool boundary convert to a DM-narratable ToolError) so an
    over-cap cast is rejected before any resource write. Reused unchanged by the in-combat path
    (story-012)."""
    if spell.max_targets is not None and len(target_ids) > spell.max_targets:
        raise ValueError(f"spell {spell.id!r} targets at most {spell.max_targets} (got {len(target_ids)})")


def normalize_target_list(spell: "Spell | Ability", target_id: str | None, target_ids: list[str]) -> list[str]:
    """Validate explicit recipients, retaining repeated projectile assignments.

    Refusing uncapped non-recipient spells closes the revival Hollow-gate bypass; validate before any resource write.
    """
    if target_id is not None:
        raise ValueError("pass target_id OR target_ids, not both")
    spec = recipient_spec(spell) or {}
    deduped = list(target_ids) if spec.get("shape") == "projectiles" else list(dict.fromkeys(target_ids))
    if not deduped:
        raise ValueError("name at least one ally")
    if spell.max_targets is None and not spec:
        raise ValueError(f"{spell.name} does not support multiple targets")
    validate_target_count(spell, deduped)
    return deduped


def set_spells(config: dict[str, Spell]) -> None:
    """Replace _spells with an already-parsed catalog (startup load, seed handoff, tests)."""
    _spells.clear()
    _spells.update(config)


def get_spell(spell_id: str) -> Spell:
    """Return the spell for an id. Raises ValueError if not loaded/unknown."""
    if spell_id not in _spells:
        raise ValueError(f"Unknown spell: {spell_id!r}")
    return _spells[spell_id]


def get_spells_by_source(source: str) -> tuple[Spell, ...]:
    """Return all loaded spells for a magic source, in load order.

    Empty tuple when the source has none loaded (e.g. an unknown source). Callers
    filter further by spell_tier (the source-keyed analogue of
    abilities.get_archetype_abilities). The level->tier unlock gate lives in
    leveling.is_spell_tier_unlocked, keyed by (archetype, tier) — spells carry no
    per-row level, and the unlock floor varies by the caster's archetype.
    """
    return tuple(s for s in _spells.values() if s.source == source)


def is_loaded() -> bool:
    """True once the spells have been populated (startup load or test seam)."""
    return bool(_spells)


def parse_spell_catalog(rows: Iterable[Mapping], creatures: Iterable[Mapping]) -> dict[str, Spell]:
    creature_rows = tuple(creatures)
    loaded = {}
    for row in rows:
        data = json.loads(row["data"]) if isinstance(row["data"], str) else row["data"]
        spell = parse_spell_row(row["id"], data)
        registration = ability_registry.spell_profile_owner(spell.id)
        if registration is not None:
            for profile in spell.ability_profiles.values():
                registration.validate_profile(spell.id, profile, creature_rows)
        loaded[spell.id] = spell
    return loaded


async def load_spells() -> None:
    """Load the spell catalog from the DB into _spells.

    Called at agent + async-worker startup beside load_abilities(). Fails loud if the
    query or a row errors. Builds a local dict then swaps in one synchronous step (no
    await between), so a malformed row fails loud WITHOUT wiping an already-loaded map
    and a concurrent get_spell never observes a half-populated map.
    """
    import db

    pool = await db.get_pool()
    rows = await pool.fetch("SELECT id, data FROM spells")
    creatures = await pool.fetch("SELECT id, data->>'category' AS category FROM creatures")
    set_spells(parse_spell_catalog(rows, creatures))
    logger.info("Loaded %d spells", len(_spells))
