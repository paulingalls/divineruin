"""Admit pack-owned abilities and expose their registered rules to the engine."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from importlib import import_module
from typing import TYPE_CHECKING, cast

from world_schema import ContentSchemaError, validate_world_row

if TYPE_CHECKING:
    from asyncpg import Connection

    from abilities import Ability
    from combat_participant import CombatParticipant
    from declarations import Declaration
    from spells import Spell


@dataclass(frozen=True)
class AbilityRegistration:
    key: str
    ability_ids: tuple[str, ...]
    spell_ids: tuple[str, ...]
    dismissal_ids: tuple[str, ...]
    parse_profile: Callable[[str, dict], object]
    validate_profile: Callable[[str, object, Sequence[Mapping]], None]
    project_profile: Callable[[object | None], object]
    require_selection: Callable[[CombatParticipant, Declaration, Spell | None], None]
    gate: Callable[[CombatParticipant, Declaration, dict, Ability | Spell], tuple[str, int | None, int | None]]
    prepare: Callable[[str, Connection], Awaitable[object]]
    transform: Callable[[CombatParticipant, str, object, dict, int | None, int | None, Connection], Awaitable[dict]]
    require_casting: Callable[[CombatParticipant, Spell], None]
    activation_refusal: Callable[[bool], str]
    require_dismissal: Callable[[CombatParticipant], None]
    end_facts: Callable[[Sequence[CombatParticipant], Mapping], dict]


@dataclass(frozen=True)
class AbilityRegistrations:
    registrations: tuple[AbilityRegistration, ...]
    actions: Mapping[str, AbilityRegistration]
    dismissals: Mapping[str, AbilityRegistration]


_installed: AbilityRegistrations | None = None


def _claim(claims: dict[str, AbilityRegistration], action_id: str, registration: AbilityRegistration) -> None:
    if action_id in claims:
        raise ContentSchemaError(
            f"ability_modules.json: duplicate id {action_id!r} claimed by {claims[action_id].key!r} "
            f"and {registration.key!r}"
        )
    claims[action_id] = registration


def admit_ability_modules(row: object) -> AbilityRegistrations:
    validate_world_row("ability_modules", "ability_modules.json", "ability_modules", row)
    registrations = []
    actions: dict[str, AbilityRegistration] = {}
    dismissals: dict[str, AbilityRegistration] = {}
    for key, module in cast(dict[str, str], row).items():
        try:
            registration = import_module(module).register()
        except Exception as exc:
            raise ContentSchemaError(f"ability_modules.json: could not register module {module!r}") from exc
        if not isinstance(registration, AbilityRegistration) or registration.key != key:
            raise ContentSchemaError(f"ability_modules.json: module {module!r} must register {key!r}")
        for role in (
            registration.parse_profile,
            registration.validate_profile,
            registration.project_profile,
            registration.require_selection,
            registration.gate,
            registration.prepare,
            registration.transform,
            registration.require_casting,
            registration.activation_refusal,
            registration.require_dismissal,
            registration.end_facts,
        ):
            if not callable(role):
                raise ContentSchemaError(f"ability_modules.json: module {module!r} has a missing hook")
        for action_id in (*registration.ability_ids, *registration.spell_ids):
            _claim(actions, action_id, registration)
        for action_id in registration.dismissal_ids:
            _claim(dismissals, action_id, registration)
        registrations.append(registration)
    return AbilityRegistrations(tuple(registrations), actions, dismissals)


def install(registrations: AbilityRegistrations) -> None:
    global _installed
    _installed = registrations


def is_loaded() -> bool:
    return _installed is not None


def installed_registrations() -> tuple[AbilityRegistration, ...]:
    return _installed.registrations if _installed is not None else ()


def for_action(action_id: str | None) -> AbilityRegistration | None:
    return _installed.actions.get(action_id) if _installed is not None and action_id is not None else None


def for_dismissal(action_id: str | None) -> AbilityRegistration | None:
    return _installed.dismissals.get(action_id) if _installed is not None and action_id is not None else None


def combat_end_facts(participants: Sequence[CombatParticipant], prior: Mapping) -> dict:
    facts = {}
    for registration in installed_registrations():
        facts.update(registration.end_facts(participants, prior))
    return facts
