"""Load companion profiles and project their authored scaling and abilities."""

import json
import logging
from dataclasses import dataclass

from catalog_parse import ATTRIBUTE_KEYS
from world_schema import validate_world_row

logger = logging.getLogger("divineruin.companion_profiles")


@dataclass(frozen=True)
class AcThreshold:
    min_level: int
    ac: int


@dataclass(frozen=True)
class AttributeScalingStep:
    level: int
    attribute: str
    amount: int


@dataclass(frozen=True)
class ScalingRules:
    hp_factor: float
    ac_thresholds: tuple[AcThreshold, ...]
    attribute_scaling: tuple[AttributeScalingStep, ...]


@dataclass(frozen=True)
class CompanionAttack:
    name: str
    type: str
    reach: str
    hit: str
    damage: str
    damage_type: str
    special: str | None = None
    scaling: str | None = None


@dataclass(frozen=True)
class CompanionPassive:
    name: str
    description: str
    unlock_level: int | None = None
    scaling: str | None = None


@dataclass(frozen=True)
class CompanionActive:
    name: str
    description: str
    frequency: str
    cost: str | None = None
    unlock_level: int | None = None
    scaling: str | None = None


@dataclass(frozen=True)
class CompanionReaction:
    name: str
    description: str
    frequency: str
    unlock_level: int | None = None


@dataclass(frozen=True)
class ProgressionMilestone:
    level: int
    gains: str


@dataclass(frozen=True)
class CompanionPortrait:
    primary: str
    alert: str


@dataclass(frozen=True)
class Companion:
    id: str
    name: str
    species: str
    personality: tuple[str, ...]
    speech_style: str
    knowledge: dict
    default_disposition: str
    tactical_preference: str
    speed: int
    base_attributes: dict[str, int]
    save_proficiencies: tuple[str, ...]
    scaling_rules: ScalingRules
    attacks: tuple[CompanionAttack, ...]
    passives: tuple[CompanionPassive, ...]
    actives: tuple[CompanionActive, ...]
    reactions: tuple[CompanionReaction, ...]
    complements: tuple[str, ...]
    voice_id: str
    errand_injury_reduction: int
    errand_frames: dict[str, str]
    gender: str
    onboarding_meeting: str
    portrait: CompanionPortrait | None = None
    age: str | None = None
    appearance: str | None = None
    mannerisms: tuple[str, ...] = ()
    backstory_summary: str | None = None
    disposition_modifiers: dict[str, int] | None = None
    secrets: tuple[str, ...] = ()
    progression: tuple[ProgressionMilestone, ...] = ()
    relationship_unlocks: dict[str, list[str]] | None = None
    voice_notes: str | None = None
    non_verbal: bool = False


_companion_profiles: dict[str, Companion] = {}


def _scaling_rules(raw: dict) -> ScalingRules:
    return ScalingRules(
        hp_factor=float(raw["hp_factor"]),
        ac_thresholds=tuple(
            AcThreshold(min_level=int(threshold["min_level"]), ac=int(threshold["ac"]))
            for threshold in raw["ac_thresholds"]
        ),
        attribute_scaling=tuple(
            AttributeScalingStep(level=int(step["level"]), attribute=step["attribute"], amount=int(step["amount"]))
            for step in raw["attribute_scaling"]
        ),
    )


def _attack(raw: dict) -> CompanionAttack:
    return CompanionAttack(
        name=raw["name"],
        type=raw["type"],
        reach=raw["reach"],
        hit=raw["hit"],
        damage=raw["damage"],
        damage_type=raw["damage_type"],
        special=raw.get("special"),
        scaling=raw.get("scaling"),
    )


def _optional_level(level: int | float | None) -> int | None:
    return None if level is None else int(level)


def parse_companion_row(companion_id: str, data: dict) -> Companion:
    validate_world_row("companions", "companions.json", companion_id, data)
    portrait = data.get("portrait")
    modifiers = data.get("disposition_modifiers")
    return Companion(
        id=companion_id,
        name=data["name"],
        species=data["species"],
        personality=tuple(data["personality"]),
        speech_style=data["speech_style"],
        knowledge=data["knowledge"],
        default_disposition=data["default_disposition"],
        tactical_preference=data["tactical_preference"],
        speed=int(data["speed"]),
        base_attributes={key: int(data["base_attributes"][key]) for key in ATTRIBUTE_KEYS},
        save_proficiencies=tuple(data["save_proficiencies"]),
        scaling_rules=_scaling_rules(data["scaling_rules"]),
        attacks=tuple(_attack(attack) for attack in data["attacks"]),
        passives=tuple(
            CompanionPassive(
                name=passive["name"],
                description=passive["description"],
                unlock_level=_optional_level(passive.get("unlock_level")),
                scaling=passive.get("scaling"),
            )
            for passive in data["passives"]
        ),
        actives=tuple(
            CompanionActive(
                name=active["name"],
                description=active["description"],
                frequency=active["frequency"],
                unlock_level=_optional_level(active.get("unlock_level")),
                scaling=active.get("scaling"),
                cost=active.get("cost"),
            )
            for active in data["actives"]
        ),
        reactions=tuple(
            CompanionReaction(
                name=reaction["name"],
                description=reaction["description"],
                frequency=reaction["frequency"],
                unlock_level=_optional_level(reaction.get("unlock_level")),
            )
            for reaction in data["reactions"]
        ),
        complements=tuple(data["complements"]),
        voice_id=data["voice_id"],
        errand_injury_reduction=int(data["errand_injury_reduction"]),
        errand_frames=data["errand_frames"],
        gender=data["gender"],
        onboarding_meeting=data["onboarding_meeting"],
        portrait=None if portrait is None else CompanionPortrait(primary=portrait["primary"], alert=portrait["alert"]),
        age=data.get("age"),
        appearance=data.get("appearance"),
        mannerisms=tuple(data.get("mannerisms", [])),
        backstory_summary=data.get("backstory_summary"),
        disposition_modifiers=None if modifiers is None else {key: int(value) for key, value in modifiers.items()},
        secrets=tuple(data.get("secrets", [])),
        progression=tuple(
            ProgressionMilestone(level=int(milestone["level"]), gains=milestone["gains"])
            for milestone in data.get("progression", [])
        ),
        relationship_unlocks=data.get("relationship_unlocks"),
        voice_notes=data.get("voice_notes"),
        non_verbal=data.get("non_verbal", False),
    )


def set_companion_profiles(config: dict[str, Companion]) -> None:
    """Test seam: populate _companion_profiles directly without going through the DB."""
    _companion_profiles.clear()
    _companion_profiles.update(config)


def get_companion_profile(companion_id: str) -> Companion:
    """Return the companion profile for an id. Raises ValueError if not loaded/unknown."""
    if companion_id not in _companion_profiles:
        raise ValueError(f"Unknown companion: {companion_id!r}")
    return _companion_profiles[companion_id]


def progression_gains_up_to(profile: Companion, player_level: int) -> tuple[ProgressionMilestone, ...]:
    return tuple(milestone for milestone in profile.progression if milestone.level <= player_level)


def select_companion_for_archetype(archetype_id: str) -> str:
    """Return the id of the one companion whose `complements` lists this archetype.

    The four `complements` lists partition the 18 archetypes exactly, so a zero-match or a
    multi-match is a content bug: raise rather than leave a new character companionless or
    silently pick one of two (constraint 4). Sync, over the already-loaded catalog.
    """
    matches = sorted(cid for cid, c in _companion_profiles.items() if archetype_id in c.complements)
    if len(matches) != 1:
        raise ValueError(f"archetype {archetype_id!r} matches {len(matches)} companions: {matches}")
    return matches[0]


def is_loaded() -> bool:
    """True once the catalog has been populated (startup load or test seam)."""
    return bool(_companion_profiles)


async def load_companion_profiles() -> None:
    """Load the companion catalog from the DB into _companion_profiles.

    Called at agent startup beside load_npcs(). Fails loud if the query or a row errors.
    Builds a local dict then swaps in one synchronous step (no await between), so a malformed
    row fails loud WITHOUT wiping an already-loaded map and a concurrent get_companion_profile
    never observes a half-populated map.
    """
    import db

    pool = await db.get_pool()
    rows = await pool.fetch("SELECT id, data FROM companions")
    loaded: dict[str, Companion] = {}
    for row in rows:
        data = json.loads(row["data"]) if isinstance(row["data"], str) else row["data"]
        loaded[row["id"]] = parse_companion_row(row["id"], data)
    _companion_profiles.clear()
    _companion_profiles.update(loaded)
    logger.info("Loaded %d companions", len(_companion_profiles))
