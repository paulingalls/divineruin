"""Admit pack-owned abilities and expose their registered rules to the engine."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from importlib import import_module
from types import ModuleType
from typing import TYPE_CHECKING, Protocol, TypeAlias, cast

from participant_state_validation import EntryValidator, ParticipantMap
from world_schema import ContentSchemaError, validate_world_row

if TYPE_CHECKING:
    from asyncpg import Connection, Pool
    from livekit.agents.voice import RunContext

    from abilities import Ability
    from ability_combat_registry import CombatAbility
    from combat_participant import CombatParticipant
    from declarations import Declaration
    from roll_interventions import Keep, RollChoices
    from session_data import SessionData
    from spells import Spell
    from structure_kind import StructureKind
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


@dataclass(frozen=True)
class SpellProfileHooks:
    parse_profile: Callable[[str, dict], object]
    validate_profile: Callable[[str, object, Sequence[Mapping]], None]
    project_profile: Callable[[object | None], object]


class RollCandidateLoader(Protocol):
    async def __call__(
        self, session: SessionData, *, queries: ModuleType, conn: Connection | None, roller: tuple[str, dict] | None
    ) -> RollChoices: ...


@dataclass(frozen=True)
class RollIntervention:
    ability_ids: tuple[str, ...]
    candidates: RollCandidateLoader
    activate: Callable[[SessionData, str, str | None, Keep | None], Awaitable[str | tuple]]


@dataclass(frozen=True)
class SocialForecastEffect:
    roll_dc: int
    exact_dc: int | None
    clear: Callable[[Connection], Awaitable[None]]
    receipt: Mapping[str, str]


class SocialForecast(Protocol):
    async def foretell(
        self,
        context: RunContext[SessionData],
        npc_id: str,
        skill: str,
        difficulty: str,
        *,
        queries: ModuleType,
        content: ModuleType,
    ) -> str: ...

    async def prepare(
        self, player: dict, player_id: str, npc_id: str, session_id: str, skill: str, base_dc: int
    ) -> SocialForecastEffect | None: ...

    async def project_patron(self, session: SessionData, result: dict) -> dict: ...


@dataclass(frozen=True)
class DirectActivation:
    ability_ids: tuple[str, ...]
    activate: Callable[[RunContext[SessionData], str | None, list[str] | None, str | None], Awaitable[str]]


JsonValue: TypeAlias = str | int | float | bool | list["JsonValue"] | dict[str, "JsonValue"] | None


class PlayerRollFactLoader(Protocol):
    async def __call__(
        self, player: dict | None, *, conn: Connection | Pool | None, skill: str | None
    ) -> JsonValue: ...


@dataclass(frozen=True)
class DamageBonus:
    accepts: Callable[[str | None], bool]
    apply: Callable[[dict | None, object, str | None], int]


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
        tuple(registrations),
        actions,
        dismissals,
        {r.key: r for r in registrations},
        interventions,
        direct_activations,
        forecast_owner,
        recharge_owners,
    )


def install(registrations: AbilityRegistrations) -> None:
    global _installed
    _installed = registrations


def is_loaded() -> bool:
    return _installed is not None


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


async def player_roll_facts(
    player: dict | None, *, conn: Connection | Pool | None = None, skill: str | None = None
) -> dict[str, JsonValue]:
    return {
        registration.key: await load(player, conn=conn, skill=skill)
        for registration in installed_registrations()
        if (load := registration.player_roll_facts) is not None
    }


def has_damage_bonus(damage_type: str | None) -> bool:
    return any(
        bonus.accepts(damage_type)
        for registration in installed_registrations()
        if (bonus := registration.damage_bonus) is not None
    )


def damage_bonus(player: dict | None, roll_facts: Mapping[str, object], damage_type: str | None) -> int:
    return sum(
        bonus.apply(player, roll_facts.get(registration.key), damage_type)
        for registration in installed_registrations()
        if (bonus := registration.damage_bonus) is not None and bonus.accepts(damage_type)
    )


def healing_bonus(roll_facts: Mapping[str, object], heals: int = 1) -> int:
    return sum(
        bonus(roll_facts.get(registration.key), heals)
        for registration in installed_registrations()
        if (bonus := registration.healing_bonus) is not None
    )


def skill_bonus(player: dict, roll_facts: Mapping[str, object] | None, skill: str) -> int:
    facts = roll_facts if roll_facts is not None else {}
    return sum(
        bonus(player, facts.get(registration.key), skill)
        for registration in installed_registrations()
        if (bonus := registration.skill_bonus) is not None
    )


def roll_intervention_for(ability_id: str | None) -> RollIntervention | None:
    registration = (
        _installed.interventions.get(ability_id) if _installed is not None and ability_id is not None else None
    )
    return registration.roll_intervention if registration is not None else None


def roll_interventions() -> Iterable[RollIntervention]:
    for registration in installed_registrations():
        if registration.roll_intervention is not None:
            yield registration.roll_intervention


def direct_activation_for(ability_id: str) -> DirectActivation | None:
    owner = _installed.direct_activations.get(ability_id) if _installed is not None else None
    return owner.direct_activation if owner is not None else None


def social_forecast() -> SocialForecast | None:
    owner = _installed.forecast_owner if _installed is not None else None
    if owner is None:
        return None
    assert owner.social_forecast is not None
    return owner.social_forecast()


async def project_patron_abilities(session: SessionData, player: dict, result: dict) -> dict:
    for registration in installed_registrations():
        if registration.patron_query is not None:
            await registration.patron_query(session, player, result)
    forecast = social_forecast()
    return await forecast.project_patron(session, result) if forecast is not None else {}


def registered_recharge_state(ability_id: str, player: dict) -> tuple[dict, dict] | None:
    owner = _installed.recharge_owners.get(ability_id) if _installed is not None else None
    return owner.recharge_states[ability_id](player) if owner is not None else None


def spell_profile_owner(spell_id: str) -> tuple[str, SpellProfileHooks] | None:
    for registration in installed_registrations():
        if spell_id in registration.spell_ids:
            assert registration.spell_profile is not None
            return registration.key, registration.spell_profile
    return None


def _claimed_runtime(registration: AbilityRegistration | None) -> AbilityRuntime | None:
    if registration is None:
        return None
    assert registration.runtime is not None, "admit_ability_modules refuses a claim without a runtime role"
    return registration.runtime()


def runtime_for_action(action_id: str | None) -> AbilityRuntime | None:
    registration = _installed.actions.get(action_id) if _installed is not None and action_id is not None else None
    return _claimed_runtime(registration)


def runtime_for_dismissal(action_id: str | None) -> AbilityRuntime | None:
    registration = _installed.dismissals.get(action_id) if _installed is not None and action_id is not None else None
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


def participant_map() -> ParticipantMap:
    return ParticipantMap(
        field="ability_states",
        legacy_keys={
            key: migration
            for registration in installed_registrations()
            for key, migration in registration.legacy_participant_keys.items()
        },
        owner_for=None if _installed is None else partial(_state_owner, _installed),
        registry_name="ability",
        legacy_error="{actor}: legacy participant key {key!r} requires migration {migration}",
        map_error="{actor}: ability_states must be an object",
        owner_error="{actor}: unregistered participant ability state {key!r}",
        entry_error="{actor}: participant ability state {key!r} must be an object",
    )


def _active_hooks(actor: CombatParticipant) -> Iterable[AbilityRuntime]:
    if not actor.ability_states:
        return
    assert _installed is not None, "Ability registry is not loaded"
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
