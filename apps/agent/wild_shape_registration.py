"""Bind Wild Shape to the ability registry without importing gameplay at seed time."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, cast

from ability_participant_registry import AbilityRuntime
from ability_registry import AbilityRegistration, SpellProfileHooks
from wild_shape_profile import PRIMAL_SPELL, WildShapeProfile, validate_form_catalog, wild_shape_profile

if TYPE_CHECKING:
    from spells import Spell

KEY = "wild_shape"
DRUID_ABILITY = "druid_wild_shape"
DISMISS_ACTION = "dismiss_wild_shape"


def spell_profile(spell: Spell) -> WildShapeProfile:
    return cast(WildShapeProfile, spell.ability_profiles[KEY])


def _validate_profile(spell_id: str, profile: object, creatures: Sequence[Mapping]) -> None:
    validate_form_catalog(spell_id, cast(WildShapeProfile, profile), creatures)


def _project_profile(profile: object | None) -> object:
    return profile


def _runtime() -> AbilityRuntime:
    from wild_shape import RUNTIME_HOOKS

    return RUNTIME_HOOKS


def register() -> AbilityRegistration:
    return AbilityRegistration(
        key=KEY,
        ability_ids=(DRUID_ABILITY,),
        spell_ids=(PRIMAL_SPELL,),
        dismissal_ids=(DISMISS_ACTION,),
        spell_profile=SpellProfileHooks(wild_shape_profile, _validate_profile, _project_profile),
        runtime=_runtime,
        legacy_participant_keys={KEY: "097"},
    )
