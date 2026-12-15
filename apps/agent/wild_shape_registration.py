"""Bind Wild Shape to the ability registry without importing gameplay at seed time."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, cast

from ability_registry import AbilityRegistration, ParticipantHooks
from wild_shape_profile import PRIMAL_SPELL, WildShapeProfile, validate_form_catalog, wild_shape_profile

if TYPE_CHECKING:
    from asyncpg import Connection

    from abilities import Ability
    from combat_participant import CombatParticipant
    from declarations import Declaration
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


def _require_selection(actor: CombatParticipant, declaration: Declaration, spell: Spell | None) -> None:
    from wild_shape import druid_profile, require_selection

    profile = druid_profile() if spell is None else spell_profile(spell)
    require_selection(actor, declaration, profile, level=actor.level)


def _gate(
    actor: CombatParticipant, declaration: Declaration, player: dict, action: Ability | Spell
) -> tuple[str, int | None, int | None]:
    from spells import Spell
    from wild_shape import druid_profile, gate

    if isinstance(action, Spell):
        profile = spell_profile(action)
        return gate(actor, declaration, player, profile, stamina_cost=profile["stamina_cost"])
    return gate(
        actor, declaration, player, druid_profile(), focus_cost=action.cost.focus, stamina_cost=action.cost.stamina
    )


async def _prepare(selection: str, conn: Connection) -> object:
    from wild_shape import prepare_form

    return await prepare_form(selection, conn)


async def _transform(
    actor: CombatParticipant,
    selection: str,
    prepared: object,
    player: dict,
    focus: int | None,
    stamina: int | None,
    conn: Connection,
) -> dict:
    from wild_shape import PreparedForm, transform

    return await transform(
        actor, selection, cast(PreparedForm, prepared), player=player, focus=focus, stamina=stamina, conn=conn
    )


def _require_casting(actor: CombatParticipant, spell: Spell) -> None:
    from wild_shape import require_casting

    require_casting(actor, spell)


def _activation_refusal(in_combat: bool) -> str:
    from wild_shape import activation_refusal

    return activation_refusal(in_combat=in_combat)


def _require_dismissal(actor: CombatParticipant) -> None:
    from wild_shape import require_dismissal

    require_dismissal(actor)


def _participant_hooks() -> ParticipantHooks:
    from wild_shape import PARTICIPANT_HOOKS

    return PARTICIPANT_HOOKS


def register() -> AbilityRegistration:
    return AbilityRegistration(
        key=KEY,
        ability_ids=(DRUID_ABILITY,),
        spell_ids=(PRIMAL_SPELL,),
        dismissal_ids=(DISMISS_ACTION,),
        parse_profile=wild_shape_profile,
        validate_profile=_validate_profile,
        project_profile=_project_profile,
        require_selection=_require_selection,
        gate=_gate,
        prepare=_prepare,
        transform=_transform,
        require_casting=_require_casting,
        activation_refusal=_activation_refusal,
        require_dismissal=_require_dismissal,
        participant_hooks=_participant_hooks,
        legacy_participant_keys={KEY: "097"},
    )
