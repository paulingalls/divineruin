"""Participant ability state, actions and combat facts."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

from ability_registry import AbilityRegistration, installed, installed_registrations
from participant_state_validation import EntryValidator, ParticipantMap

if TYPE_CHECKING:
    from asyncpg import Connection

    from abilities import Ability
    from ability_registry import AbilityRegistrations
    from combat_participant import CombatParticipant
    from declarations import Declaration
    from spells import Spell
    from temp_hp import Damage


@dataclass(frozen=True)
class AbilityRuntime:
    require_selection: Callable[[CombatParticipant, Declaration, Spell | None], None]
    gate: Callable[[CombatParticipant, Declaration, dict, Ability | Spell], tuple[str, int | None, int | None]]
    prepare: Callable[[str, Connection], Awaitable[object]]
    transform: Callable[[CombatParticipant, str, object, dict, int | None, int | None, Connection], Awaitable[dict]]
    require_casting: Callable[[CombatParticipant, Spell], None]
    activation_refusal: Callable[[bool], str]
    require_dismissal: Callable[[CombatParticipant], object]
    validate: Callable[[dict], None]
    damage_pool: Callable[[CombatParticipant], int]
    land_damage: Callable[[CombatParticipant, Damage], dict]
    roster: Callable[[CombatParticipant], dict]
    ui: Callable[[CombatParticipant], dict]
    hot_line: Callable[[CombatParticipant], str]
    normalize_declaration: Callable[[CombatParticipant, dict], dict]
    dismiss: Callable[[CombatParticipant], dict]
    settlement_facts: Callable[[Sequence[dict]], dict]
    end_facts: Callable[[Sequence[CombatParticipant], Mapping], dict]


def _claimed_runtime(registration: AbilityRegistration | None) -> AbilityRuntime | None:
    if registration is None:
        return None
    assert registration.runtime is not None, "admit_ability_modules refuses a claim without a runtime role"
    return registration.runtime()


def runtime_for_action(action_id: str | None) -> AbilityRuntime | None:
    registrations = installed()
    registration = registrations.actions.get(action_id) if registrations is not None and action_id is not None else None
    return _claimed_runtime(registration)


def runtime_for_dismissal(action_id: str | None) -> AbilityRuntime | None:
    registrations = installed()
    registration = (
        registrations.dismissals.get(action_id) if registrations is not None and action_id is not None else None
    )
    return _claimed_runtime(registration)


def runtime_factories() -> Iterable[tuple[str, Callable[[], AbilityRuntime]]]:
    for registration in installed_registrations():
        if registration.runtime is not None:
            yield registration.key, registration.runtime


def combat_end_facts(participants: Sequence[CombatParticipant], prior: Mapping) -> dict:
    facts = {}
    for _, runtime in runtime_factories():
        facts.update(runtime().end_facts(participants, prior))
    return facts


def _validate_owned_state(
    key: str, runtime: Callable[[], AbilityRuntime], actor: dict, entry: dict, _round_number: int
) -> None:
    try:
        runtime().validate(entry)
    except ValueError as exc:
        raise ValueError(f"{actor['id']}: invalid participant ability state {key!r}: {exc}") from exc


def _state_owner(registrations: AbilityRegistrations, key: str) -> EntryValidator:
    runtime = registrations.by_key[key].runtime
    if runtime is None:
        raise KeyError(key)
    return partial(_validate_owned_state, key, runtime)


def participant_map() -> ParticipantMap:
    registrations = installed()
    return ParticipantMap(
        field="ability_states",
        legacy_keys={
            key: migration
            for registration in installed_registrations()
            for key, migration in registration.legacy_participant_keys.items()
        },
        owner_for=None if registrations is None else partial(_state_owner, registrations),
        registry_name="ability",
        legacy_error="{actor}: legacy participant key {key!r} requires migration {migration}",
        map_error="{actor}: ability_states must be an object",
        owner_error="{actor}: unregistered participant ability state {key!r}",
        entry_error="{actor}: participant ability state {key!r} must be an object",
    )


def _active_hooks(actor: CombatParticipant) -> Iterable[AbilityRuntime]:
    if not actor.ability_states:
        return
    assert installed() is not None, "Ability registry is not loaded"
    for key, runtime in runtime_factories():
        if key in actor.ability_states:
            yield runtime()


def damage_pool(actor: CombatParticipant) -> int:
    pools = [pool for hooks in _active_hooks(actor) if (pool := hooks.damage_pool(actor))]
    if len(pools) > 1:
        raise ValueError(f"{actor.id}: multiple active ability damage pools")
    return pools[0] if pools else 0


def land_damage(actor: CombatParticipant, impact: Damage) -> dict:
    facts = {}
    for hooks in _active_hooks(actor):
        facts.update(hooks.land_damage(actor, impact))
    return facts


def roster_facts(actor: CombatParticipant) -> dict:
    return {key: value for hooks in _active_hooks(actor) for key, value in hooks.roster(actor).items()}


def ui_facts(actor: CombatParticipant) -> dict:
    return {key: value for hooks in _active_hooks(actor) for key, value in hooks.ui(actor).items()}


def hot_line(actor: CombatParticipant) -> str:
    return "".join(hooks.hot_line(actor) for hooks in _active_hooks(actor))


def normalize_declaration(actor: CombatParticipant, declaration: dict) -> dict:
    for hooks in _active_hooks(actor):
        declaration = hooks.normalize_declaration(actor, declaration)
    return declaration


def settlement_facts(packets: Sequence[dict]) -> dict:
    return {
        key: value for _, runtime in runtime_factories() for key, value in runtime().settlement_facts(packets).items()
    }
