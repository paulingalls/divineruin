"""Admit pack-owned abilities and expose their registered rules to the engine."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from importlib import import_module
from typing import TYPE_CHECKING, Protocol, cast

from world_schema import ContentSchemaError, validate_world_row

if TYPE_CHECKING:
    from asyncpg import Connection

    from ability_activation_registry import DirectActivation, RollIntervention, SocialForecast
    from ability_combat_registry import AbilityContinuation, CombatAbility
    from ability_participant_registry import AbilityRuntime
    from ability_roll_registry import DamageBonus, PlayerRollFactLoader
    from combat_state import CombatState
    from session_data import SessionData
    from structure_kind import StructureKind


@dataclass(frozen=True)
class SpellProfileHooks:
    parse_profile: Callable[[str, dict], object]
    validate_profile: Callable[[str, object, Sequence[Mapping]], None]
    project_profile: Callable[[object | None], object]


class PostCast(Protocol):
    async def __call__(self, actor_id: str, packet: dict, *, conn: Connection) -> bool: ...


@dataclass(frozen=True)
class AbilityRegistration:
    key: str
    ability_ids: tuple[str, ...] = ()
    spell_ids: tuple[str, ...] = ()
    dismissal_ids: tuple[str, ...] = ()
    runtime: Callable[[], AbilityRuntime] | None = None
    spell_profile: SpellProfileHooks | None = None
    roll_intervention: RollIntervention | None = None
    social_forecast: Callable[[], SocialForecast] | None = None
    direct_activation: DirectActivation | None = None
    patron_query: Callable[[SessionData, dict, dict], Awaitable[None]] | None = None
    recharge_states: Mapping[str, Callable[[dict], tuple[dict, dict]]] = field(default_factory=dict)
    legacy_participant_keys: Mapping[str, str] = field(default_factory=dict)
    player_roll_facts: PlayerRollFactLoader | None = None
    damage_bonus: DamageBonus | None = None
    healing_bonus: Callable[[object, int], int] | None = None
    skill_bonus: Callable[[dict, object, str], int] | None = None
    post_cast: PostCast | None = None
    structure_kind: Callable[[], StructureKind] | None = None
    combat: CombatAbility | None = None
    continuation: AbilityContinuation | None = None
    combat_activation_prompt: str = ""
    restore_scene: Callable[[CombatState, CombatState], None] | None = None
    legacy_combat_keys: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class AbilityRegistrations:
    registrations: tuple[AbilityRegistration, ...]
    actions: Mapping[str, AbilityRegistration]
    dismissals: Mapping[str, AbilityRegistration]
    by_key: Mapping[str, AbilityRegistration]
    interventions: Mapping[str, AbilityRegistration]
    direct_activations: Mapping[str, AbilityRegistration]
    forecast_owner: AbilityRegistration | None
    recharge_owners: Mapping[str, AbilityRegistration]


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
    interventions: dict[str, AbilityRegistration] = {}
    direct_activations: dict[str, AbilityRegistration] = {}
    forecast_owner = None
    recharge_owners: dict[str, AbilityRegistration] = {}
    for key, module in cast(dict[str, str], row).items():
        try:
            registration = import_module(module).register()
        except Exception as exc:
            raise ContentSchemaError(f"ability_modules.json: could not register module {module!r}") from exc
        if not isinstance(registration, AbilityRegistration) or registration.key != key:
            raise ContentSchemaError(f"ability_modules.json: module {module!r} must register {key!r}")
        for spell_id in registration.spell_ids:
            if registration.spell_profile is None:
                raise ContentSchemaError(
                    f"ability_modules.json: module {module!r} claims spell {spell_id!r} without a spell-profile role"
                )
        claimed = (*registration.ability_ids, *registration.spell_ids, *registration.dismissal_ids)
        if claimed and registration.runtime is None:
            raise ContentSchemaError(
                f"ability_modules.json: module {module!r} claims {claimed[0]!r} without a participant-state runtime role"
            )
        for action_id in (*registration.ability_ids, *registration.spell_ids):
            _claim(actions, action_id, registration)
        for action_id in registration.dismissal_ids:
            _claim(dismissals, action_id, registration)
        if registration.roll_intervention is not None:
            for action_id in registration.roll_intervention.ability_ids:
                _claim(interventions, action_id, registration)
        if registration.direct_activation is not None:
            for action_id in registration.direct_activation.ability_ids:
                _claim(direct_activations, action_id, registration)
        if registration.social_forecast is not None:
            if forecast_owner is not None:
                raise ContentSchemaError(
                    f"ability_modules.json: social forecast claimed by {forecast_owner.key!r} and {registration.key!r}"
                )
            forecast_owner = registration
        for ability_id in registration.recharge_states:
            _claim(recharge_owners, ability_id, registration)
        registrations.append(registration)
    all_actions = actions.copy()
    for alternate in (interventions, direct_activations):
        for action_id, registration in alternate.items():
            _claim(all_actions, action_id, registration)
    return AbilityRegistrations(
        registrations=tuple(registrations),
        actions=actions,
        dismissals=dismissals,
        by_key={r.key: r for r in registrations},
        interventions=interventions,
        direct_activations=direct_activations,
        forecast_owner=forecast_owner,
        recharge_owners=recharge_owners,
    )


def install(registrations: AbilityRegistrations) -> None:
    global _installed
    _installed = registrations


def is_loaded() -> bool:
    return _installed is not None


def installed() -> AbilityRegistrations | None:
    return _installed


def installed_registrations() -> tuple[AbilityRegistration, ...]:
    return _installed.registrations if _installed is not None else ()


def registration_for_key(key: str) -> AbilityRegistration | None:
    return _installed.by_key.get(key) if _installed is not None else None


async def settle_post_cast(actor_id: str, packet: dict, *, conn: Connection) -> bool:
    """Settle registered cast effects in the caller's transaction and request a refresh after commit."""
    refresh = False
    for registration in installed_registrations():
        if registration.post_cast is not None:
            requested = await registration.post_cast(actor_id, packet, conn=conn)
            refresh = refresh or requested
    return refresh


def spell_profile_owner(spell_id: str) -> tuple[str, SpellProfileHooks] | None:
    for registration in installed_registrations():
        if spell_id in registration.spell_ids:
            assert registration.spell_profile is not None
            return registration.key, registration.spell_profile
    return None


def structure_kind(kind: str | None) -> StructureKind | None:
    if kind is None:
        return None
    registration = registration_for_key(kind)
    if registration is None or registration.structure_kind is None:
        raise ValueError(f"Unregistered structure kind {kind!r}")
    return registration.structure_kind()


def validate_combat_keys(data: dict) -> None:
    legacy = {
        key: migration
        for registration in installed_registrations()
        for key, migration in registration.legacy_combat_keys.items()
    }
    if not legacy:
        return
    pending: list[object] = [data]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            for key in value:
                if key in legacy:
                    raise ValueError(f"Legacy combat key {key!r} requires migration {legacy[key]}")
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
