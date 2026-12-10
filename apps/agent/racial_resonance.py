"""Load the heterogeneous racial Resonance modifiers used by casting and session rules."""

import json
import logging
from dataclasses import dataclass
from typing import cast

from world_schema import ContentSchemaError, validate_world_row

logger = logging.getLogger("divineruin.racial_resonance")


@dataclass(frozen=True)
class RacialResonance:
    race: str
    name: str
    modifiers: dict[str, object]
    creation_name: str
    description: str
    card_description: str
    attribute_bonuses: dict[str, int]
    class_primary_bonus: int


# Module-level runtime-loaded bonuses, keyed by race id. Populated by load_racial_resonance()
# at startup, or by set_racial_bonuses() in tests.
_bonuses: dict[str, RacialResonance] = {}


def parse_racial_resonance_row(race_id: str, data: dict) -> RacialResonance:
    validate_world_row("racial_resonance_bonuses", "racial_resonance_bonuses.json", race_id, data)
    if data["id"] != race_id:
        raise ContentSchemaError(f"racial_resonance_bonuses.json: {race_id}: /id: does not match the catalog key")
    return RacialResonance(
        race=race_id,
        name=data["name"],
        creation_name=data["creation_name"],
        description=data["description"],
        card_description=data["card_description"],
        attribute_bonuses={key: int(value) for key, value in data["attribute_bonuses"].items()},
        class_primary_bonus=int(data["class_primary_bonus"]),
        modifiers={key: int(value) if isinstance(value, float) else value for key, value in data["modifiers"].items()},
    )


def set_racial_bonuses(config: dict[str, RacialResonance]) -> None:
    """Test seam: populate _bonuses directly without going through the DB."""
    _bonuses.clear()
    _bonuses.update(config)


def get_race(race_id: str) -> RacialResonance:
    if race_id not in _bonuses:
        raise ValueError(f"Unknown race: {race_id!r}")
    return _bonuses[race_id]


def is_known_race(race_id: str) -> bool:
    return race_id in _bonuses


def get_racial_resonance_modifier(race: str, modifier_type: str) -> object:
    """Return a race's modifier value (int | bool | str) for a modifier_type.

    Fails loud on an unknown race or an unknown modifier_type for that race — never a silent
    default. Call sites guard by race (e.g. cast_spell only reads primal_reduction for a
    Korath), so a raise here means a real wiring defect.
    """
    if race not in _bonuses:
        raise ValueError(f"Unknown race: {race!r}")
    modifiers = _bonuses[race].modifiers
    if modifier_type not in modifiers:
        raise ValueError(f"race {race!r} has no modifier {modifier_type!r}")
    return modifiers[modifier_type]


# Thessyn Deep Adaptation (spec docs/game_mechanics/game_mechanics_magic.md §270-276): the
# Flickering band-shift applies only once the player has played this many sessions.
_THESSYN_DEEP_ADAPTATION_SESSIONS = 10


def compute_flickering_bonus(race: str, session_count: int) -> int:
    """Return the Thessyn Flickering band-shift gated on race + session count.

    The seeded flickering_threshold_bonus (content-driven, never hardcoded) when race is
    'thessyn' AND session_count >= 10 (Deep Adaptation, spec 270-276); 0 otherwise. Pure and
    content-agnostic so the agent session-init (story-004) and the cast site (story-005) call
    it instead of inlining the gate. Non-Thessyn races short-circuit to 0 and never hit the
    lookup; a misconfigured Thessyn row fails loud via get_racial_resonance_modifier.
    """
    if race == "thessyn" and session_count >= _THESSYN_DEEP_ADAPTATION_SESSIONS:
        bonus = get_racial_resonance_modifier("thessyn", "flickering_threshold_bonus")
        # _EXPECTED_MODIFIERS validates this as int at load (parse_int, fail-loud), so the
        # table cannot hold a non-int here; cast for the type-checker (house idiom, db.py:95).
        return cast(int, bonus)
    return 0


def is_loaded() -> bool:
    """True once the bonuses have been populated (startup load or test seam)."""
    return bool(_bonuses)


async def load_racial_resonance() -> None:
    """Load the racial Resonance bonus table from the DB into _bonuses.

    Called at agent + async-worker startup beside load_spells()/load_abilities(). Fails loud
    if the query or a row errors. Builds a local dict then swaps in one synchronous step (no
    await between), so a malformed row fails loud WITHOUT wiping an already-loaded map and a
    concurrent get_racial_resonance_modifier never observes a half-populated map.
    """
    import db

    pool = await db.get_pool()
    rows = await pool.fetch("SELECT id, data FROM racial_resonance_bonuses")
    loaded: dict[str, RacialResonance] = {}
    for row in rows:
        data = json.loads(row["data"]) if isinstance(row["data"], str) else row["data"]
        loaded[row["id"]] = parse_racial_resonance_row(row["id"], data)
    _bonuses.clear()
    _bonuses.update(loaded)
    logger.info("Loaded %d racial resonance bonuses", len(_bonuses))
