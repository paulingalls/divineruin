"""Load archetype abilities and compose spell grants with the spell catalog."""

import json
import logging
from dataclasses import dataclass
from typing import Literal, get_args

import conditions
import spells
from world_schema import validate_world_row

logger = logging.getLogger("divineruin.abilities")

AbilityType = Literal["core", "reaction", "elective"]

# Closed vocabulary for a reaction ability's trigger window (story-001), derived from the
# trigger event each reaction row already names in its `effect` prose. Public because it is one
# half of a two-sided contract: reaction_windows mints the triggers a held enemy action offers,
# and validate_reaction_activation matches a reaction's `window` against them, so a member here
# with no producer is a reaction nobody can spend (tests/combat/test_reaction_resolution.py).
ReactionWindow = Literal[
    "on_hit",
    "on_ally_hit",
    "on_targeted",
    "on_ally_targeted",
    "on_enemy_miss",
    "on_enemy_move",
    "on_condition_imposed",
    "on_spell_cast",
    "on_enemy_action",
]
REACTION_WINDOWS = frozenset(get_args(ReactionWindow))


@dataclass(frozen=True)
class Cost:
    stamina: int
    focus: int
    scaling: str | None  # variable/pool cost detail (e.g. Divine Smite, Lay on Hands)


@dataclass(frozen=True)
class Ability:
    id: str
    archetype_id: str
    name: str
    ability_type: AbilityType
    level_requirement: int
    cost: Cost
    effect: str
    narration_cue: str
    # Set on caster CORE rows that are spell-backed (Arcane Bolt, Sacred Flame, …).
    # The row is the archetype ACCESS grant + narration flavor; the cast DATA
    # (cost/effect/level) is composed from spells.json via this id, so the
    # catalog stays the single source for that data (no drift). None for non-spell rows.
    spell_id: str | None = None
    # M4.8 story-005: the beneficial condition this ability PRODUCES on its target (e.g. "inspired"),
    # or None for an ability that applies no condition. Optional + forward-compatible: existing rows
    # omit it. When present, parse_ability_row fail-louds an unknown type against CONDITION_CATALOG.
    applies_condition: str | None = None
    save: str | None = None
    dc_attribute: str | None = None
    # M4.8 story-016: max ally count for a multi-target condition ability (e.g. bard_mass_inspire).
    # None = single-target only (the same contract as spells.Spell.max_targets, shared via the
    # normalize_target_list targeting SSOT). A positive int caps the party-wide buff.
    max_targets: int | None = None
    # story-001: the trigger event a REACTION ability fires on (e.g. "on_hit"). Required
    # iff ability_type == "reaction", forbidden otherwise — parse_ability_row enforces both
    # directions fail-loud. None for every core/elective row.
    window: ReactionWindow | None = None


# Module-level runtime-loaded abilities, keyed by ability id. Populated by
# load_abilities() at startup, or by set_abilities() in tests.
_abilities: dict[str, Ability] = {}


def authored_cost(data: dict) -> Cost:
    return Cost(stamina=int(data["stamina"]), focus=int(data["focus"]), scaling=data["scaling"])


def parse_ability_row(ability_id: str, data: dict) -> Ability:
    validate_world_row("archetype_abilities", "archetype_abilities.json", ability_id, data)
    applies_condition = data.get("applies_condition")
    if applies_condition is not None:
        conditions.assert_known_condition(applies_condition, f"ability {ability_id!r}")
    spell_id = data.get("spell_id")
    # A spell grant uses the cast cost from the already-loaded spell catalog.
    cost = (
        authored_cost(data["cost"])
        if spell_id is None
        else Cost(stamina=0, focus=spells.get_spell(spell_id).focus_cost, scaling=None)
    )
    max_targets = data.get("max_targets")
    return Ability(
        id=ability_id,
        archetype_id=data["archetype_id"],
        name=data["name"],
        ability_type=data["ability_type"],
        level_requirement=int(data["level_requirement"]),
        cost=cost,
        effect=data["effect"],
        narration_cue=data["narration_cue"],
        spell_id=spell_id,
        applies_condition=applies_condition,
        save=data.get("save"),
        dc_attribute=data.get("dc_attribute"),
        max_targets=None if max_targets is None else int(max_targets),
        window=data.get("window"),
    )


def set_abilities(config: dict[str, Ability]) -> None:
    """Test seam: populate _abilities directly without going through the DB."""
    _abilities.clear()
    _abilities.update(config)


def get_ability(ability_id: str) -> Ability:
    """Return the ability for an id. Raises ValueError if not loaded/unknown."""
    if ability_id not in _abilities:
        raise ValueError(f"Unknown ability: {ability_id!r}")
    return _abilities[ability_id]


def get_archetype_abilities(archetype_id: str) -> tuple[Ability, ...]:
    """Return all loaded abilities for an archetype, in load order.

    Empty tuple when the archetype has none loaded (e.g. an unknown id). Callers
    filter by ability_type / level_requirement (e.g. the L4/L8 elective pools).
    """
    return tuple(a for a in _abilities.values() if a.archetype_id == archetype_id)


def owns_ability(
    player_class: str | None,
    player_level: int,
    ability: Ability,
    *,
    owns_elective: bool,
) -> bool:
    """Whether a player owns a base ability — the predicate activate, the combat
    declaration gate, the reaction offer and query_info share.

    Nothing is owned below its level_requirement. Past that, two ownership rules, keyed on ability_type (migration 030): core and reaction
    abilities are always-known, derived from the archetype, with NO
    character_abilities row — so they are owned iff the player's class is the
    ability's archetype. Elective techniques DO get a row when chosen, so their
    ownership is the EXISTS-on-character_abilities result the caller passes as
    owns_elective (computed lazily, only when needed — core/reaction skip the DB).
    """
    if player_level < ability.level_requirement:
        return False
    if ability.ability_type == "elective":
        return owns_elective
    return player_class == ability.archetype_id


def is_loaded() -> bool:
    """True once the abilities have been populated (startup load or test seam)."""
    return bool(_abilities)


async def load_abilities() -> None:
    """Load the archetype abilities from the DB into _abilities.

    Called from agent.py (dm_session, guarded) and async_worker.py startup. Fails
    loud if the query or a row errors. Builds a local dict then swaps in one
    synchronous step (no await between), so a malformed row fails loud WITHOUT
    wiping an already-loaded map and a concurrent get_ability never observes a
    half-populated map.
    """
    import db

    pool = await db.get_pool()
    rows = await pool.fetch("SELECT id, data FROM archetype_abilities")
    loaded: dict[str, Ability] = {}
    for row in rows:
        data = json.loads(row["data"]) if isinstance(row["data"], str) else row["data"]
        loaded[row["id"]] = parse_ability_row(row["id"], data)
    _abilities.clear()
    _abilities.update(loaded)
    logger.info("Loaded %d archetype abilities", len(_abilities))
