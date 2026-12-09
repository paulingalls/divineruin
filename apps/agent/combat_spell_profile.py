"""Catalog-owned spell formulas and combat recipient preflight."""

import re
from collections.abc import Mapping
from itertools import pairwise
from typing import TYPE_CHECKING, Any, Literal, NotRequired, TypedDict

from condition_catalog import CONDITION_CATALOG, REACTIONS_SUPPRESSED
from world_schema import schema_pattern

if TYPE_CHECKING:
    from abilities import Ability
    from spells import Spell

DICE = re.compile(schema_pattern("spell_damage.schema.json", "$defs", "dice"))


class CubeRecipients(TypedDict):
    shape: Literal["cube"]
    side_ft: float


class SaveConditionProfile(TypedDict):
    save: str | None
    condition: str
    resave: str | None
    recipients: NotRequired[CubeRecipients]
    attribute: NotRequired[str]
    target_category: NotRequired[str]
    hp_ceiling: NotRequired[int]


class HealProfile(TypedDict):
    dice: str
    recipients: Literal["single", "selected", "all_allies"]
    attribute: NotRequired[str]
    out_of_combat_only: NotRequired[bool]
    regeneration_rounds: NotRequired[int]


class ItemCreationProfile(TypedDict):
    item_id: str
    quantity: int


def damage_profile(raw: dict | None) -> dict | None:
    if raw is None:
        return None
    profile = dict(raw)
    if "rider" in profile:
        rider = profile["rider"]
        if rider["condition"] not in CONDITION_CATALOG or (rider["expires"] == "caster_turn_start") != (
            rider["condition"] == REACTIONS_SUPPRESSED
        ):
            raise ValueError("invalid combat_damage rider")
    for key in ("projectiles", "hollow_dice"):
        if key in profile:
            profile[key] = int(profile[key])
    for key in ("scaling", "projectile_scaling"):
        if key in profile:
            steps = [[int(level), int(count)] for level, count in profile[key]]
            if any(left[0] >= right[0] for left, right in pairwise(steps)):
                raise ValueError(f"invalid combat_damage {key} threshold order")
            profile[key] = steps
    if "recipients" in profile:
        spec = profile["recipients"]
        profile["recipients"] = {**spec, **{key: int(spec[key]) for key in ("placements", "cap") if key in spec}}
    return profile


def scaled(profile, key, base, level):
    return next((count for threshold, count in reversed(profile.get(key, [])) if level >= threshold), base)


def recipient_spec(spell: "Spell | Ability") -> Mapping[str, Any] | None:
    for profile in (getattr(spell, "save_condition", None), getattr(spell, "combat_damage", None)):
        if profile and "recipients" in profile:
            return profile["recipients"]
    return None


def validate_target(state, caster, declaration, spell):
    from combat_ability_save import BENEFICIAL_CONDITIONS
    from combat_down import is_terminally_down
    from condition_catalog import INVISIBLE
    from condition_produce import resolve_effective_targets
    from spell_condition_cleanse import GREATER_RESTORATION, combat_target
    from spell_invisibility import require_clear_outline
    from spells import validate_target_count

    if spell.id == GREATER_RESTORATION:
        combat_target(state, caster.id, declaration.target_id, declaration.target_ids)
        return
    if (heal := spell.heal) is not None:
        from combat_spell_heal import combat_recipients

        combat_recipients(state, caster, declaration, spell, heal)
        return
    if spell.save_condition is not None:
        from combat_spell_condition import validate_targets as validate_condition_targets

        validate_condition_targets(state, caster, declaration, spell)
        return
    if spell.applies_condition in BENEFICIAL_CONDITIONS:
        targets = resolve_effective_targets(
            declaration.target_ids, declaration.target_id, self_value=caster.id, dedup=True
        )
        validate_target_count(spell, targets)
        for target_id in targets:
            target = state.get_participant(target_id)
            if target is None or not target.is_ally or is_terminally_down(target):
                raise ValueError(f"{spell.name} requires an ally in the fight who is alive: {target_id}")
            if spell.applies_condition == INVISIBLE:
                require_clear_outline(target)
        return
    profile = getattr(spell, "combat_damage", None)
    if profile is None or profile["resolution"] == "deferred":
        return
    if profile.get("recipients"):
        from combat_spell_recipients import select

        select(state, caster, declaration, spell, require_live=True)
        if profile.get("choices") and declaration.argument_type not in profile["choices"]:
            raise ValueError(f"{spell.name} requires argument_type {', '.join(profile['choices'])}")
        return
    if declaration.target_ids:
        raise ValueError("Damage spells affect one declared recipient; use one target, other recipients are deferred")
    if not declaration.target_id and profile.get("optional_target"):
        return
    target = state.get_participant(declaration.target_id)
    if target is None or target.is_ally == caster.is_ally or target.is_fallen:
        raise ValueError(f"{spell.name} requires one live enemy combat participant")
    if profile.get("choices") and declaration.argument_type not in profile["choices"]:
        raise ValueError(f"{spell.name} requires argument_type {', '.join(profile['choices'])}")
