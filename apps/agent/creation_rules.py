"""Pure-function character creation rules. Zero IO, zero async.

All functions are deterministic and fully testable without external dependencies.
"""

from __future__ import annotations

from datetime import UTC, datetime

from archetypes import get_archetype_chassis, is_known
from creation_deities import get_deities
from hp_scaling import calculate_max_hp
from racial_resonance import get_race
from rules_engine import attribute_modifier, calculate_max_pools
from spells import get_spells_by_source
from world_cultures import culture_affinities, get_starting_location

STANDARD_ARRAY = (16, 14, 13, 12, 10, 8)
CATEGORY_ATTRIBUTE_ORDER = {
    "martial": ("strength", "constitution", "dexterity", "wisdom", "charisma", "intelligence"),
    "arcane": ("intelligence", "dexterity", "constitution", "wisdom", "charisma", "strength"),
    "primal": ("wisdom", "constitution", "strength", "dexterity", "intelligence", "charisma"),
    "divine": ("wisdom", "constitution", "charisma", "strength", "dexterity", "intelligence"),
    "shadow": ("dexterity", "charisma", "constitution", "intelligence", "wisdom", "strength"),
    "support": ("charisma", "dexterity", "wisdom", "constitution", "intelligence", "strength"),
}

_SINGLE_SOURCES = frozenset({"arcane", "divine", "primal"})


def select_starting_spells(archetype_id: str, magic_source: str | None) -> list[str]:
    """Return the starting elective spell ids for a new character (pre-game training).

    Pick the lowest spell ID per authored starting tier from the archetype's source.
    """
    tiers = get_archetype_chassis(archetype_id).starting_spell_tiers
    if not tiers or magic_source not in _SINGLE_SOURCES:
        return []
    by_source = get_spells_by_source(magic_source)
    chosen: list[str] = []
    for tier in tiers:
        ids = sorted(s.id for s in by_source if s.spell_tier == tier and s.retired is None)
        if not ids:
            raise ValueError(f"spell catalog has no {tier!r} spell for source {magic_source!r}")
        chosen.append(ids[0])
    return chosen


def generate_attributes(race_id: str, class_id: str) -> dict[str, int]:
    """Category-recommended standard array, then racial bonuses including any class-primary adjustment."""
    cls = get_archetype_chassis(class_id)
    race = get_race(race_id)
    attrs: dict[str, int] = dict(zip(CATEGORY_ATTRIBUTE_ORDER[cls.category], STANDARD_ARRAY, strict=True))

    for attr, bonus in race.attribute_bonuses.items():
        attrs[attr] += bonus

    attrs[cls.primary_attribute] += race.class_primary_bonus

    return attrs


def calculate_starting_hp(class_id: str, constitution: int) -> dict[str, int]:
    """Chassis level-1 max HP (hp_base + CON modifier). Returns {current, max}.

    Derives from the archetype chassis SSOT (story-004), so a freshly-created
    character's max HP matches what the leveling system computes for level 1 —
    no longer the stale ClassData.hit_die.
    """
    con_mod = attribute_modifier(constitution)
    try:
        hp = calculate_max_hp(class_id, 1, con_mod)
    except ValueError:
        return {"current": 10, "max": 10}  # unknown archetype fallback
    return {"current": hp, "max": hp}


def calculate_ac(equipment: dict, dexterity: int) -> int:
    """AC from armor ac_bonus + DEX modifier (capped by armor type) + shield."""
    dex_mod = attribute_modifier(dexterity)

    armor = equipment.get("armor")
    if armor is None:
        base_ac = 10 + dex_mod
    else:
        base_ac = armor.get("ac_bonus", 10)
        weight = armor.get("weight_class")
        if weight is None:
            # Legacy starter loadouts carry only base AC.
            weight = "heavy" if base_ac >= 15 else "medium" if base_ac >= 12 else "light"
        if weight == "medium":
            base_ac += min(dex_mod, 2)
        elif weight == "light":
            base_ac += dex_mod

    shield = equipment.get("shield")
    if shield is not None:
        base_ac += shield.get("ac_bonus", 0)

    return base_ac


def get_skill_proficiencies(class_id: str, skill_choices: list[str] | None = None) -> list[str]:
    """Return skill proficiencies for a class.

    If skill_choices is provided and valid, use those. Otherwise, default to
    the first N from the chassis skill pool (the SSOT — story-004).
    """
    if not is_known(class_id):
        return []
    chassis = get_archetype_chassis(class_id)

    options = chassis.skill_options
    if skill_choices:
        # Validate choices are from the class pool and correct count
        valid = [s for s in skill_choices if s in options]
        if len(valid) == chassis.num_skill_choices:
            return valid

    # Default: first N from the chassis skill pool
    return list(options[: chassis.num_skill_choices])


def infer_culture(race_id: str, class_id: str, deity_id: str | None) -> list[str]:
    """Return 1-3 culture IDs ranked by narrative fit.

    Scoring: +3 race match, +2 category match, +2 deity match, +weight.
    """
    category = get_archetype_chassis(class_id).category if is_known(class_id) else ""
    deity = deity_id or "none"

    scored: list[tuple[int, str]] = []
    for culture_id, info in culture_affinities():
        score = int(info["weight"])
        if race_id in info["races"]:
            score += 3
        if category in info["categories"]:
            score += 2
        if deity in info["deities"]:
            score += 2
        scored.append((score, culture_id))

    scored.sort(key=lambda x: x[0], reverse=True)

    # Return top 1-3 based on score spread
    results = [scored[0][1]]
    top_score = scored[0][0]
    for score, cid in scored[1:3]:
        if score >= top_score - 2:
            results.append(cid)
    return results


def build_character_data(
    name: str,
    race_id: str,
    class_id: str,
    deity_id: str | None,
    backstory: str,
    skill_choices: list[str] | None = None,
    *,
    created_at: datetime,
) -> dict:
    """Compose all creation rules into the complete player data JSONB dict.

    Output shape matches players.json + race/deity fields.
    """
    if created_at.tzinfo is None or created_at.utcoffset() is None:
        raise ValueError("created_at must have a timezone")
    if deity_id is not None and deity_id != "none" and deity_id not in get_deities():
        raise ValueError(f"Unknown deity: {deity_id}")

    if not is_known(class_id):
        raise ValueError(f"Unknown class: {class_id}")
    chassis = get_archetype_chassis(class_id)

    attributes = generate_attributes(race_id, class_id)
    hp = calculate_starting_hp(class_id, attributes["constitution"])
    equipment = chassis.starting_equipment
    ac = calculate_ac(equipment, attributes["dexterity"])
    proficiencies = get_skill_proficiencies(class_id, skill_choices)

    cultures = infer_culture(race_id, class_id, deity_id)
    location_id = get_starting_location(cultures[0])

    maxima = calculate_max_pools(class_id, 1, {key: attribute_modifier(value) for key, value in attributes.items()})
    pools = {
        key: {"current": maximum, "max": maximum}
        for key in ("stamina", "focus")
        if (maximum := getattr(maxima, key)) is not None
    }
    return {
        **pools,
        "name": name,
        "race": race_id,
        "class": class_id,
        "level": 1,
        "xp": 0,
        "speed": 30,
        "location_id": location_id,
        "attributes": attributes,
        "hp": hp,
        "ac": ac,
        "proficiencies": proficiencies,
        "saving_throw_proficiencies": list(chassis.save_proficiencies),
        "equipment": equipment,
        "inventory": [],
        "gold": chassis.starting_gold,
        "backstory": backstory,
        "deity": deity_id,
        "culture": cultures[0],
        "divine_favor": {
            "patron": deity_id or "none",
            "level": 0,
            "max": 100,
            "last_whisper_level": 0,
            "last_served_at": created_at.astimezone(UTC).isoformat(),
        },
    }
