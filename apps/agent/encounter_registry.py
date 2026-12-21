"""Encounter hooks supplied by the loaded encounter pack."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from importlib import import_module
from typing import TYPE_CHECKING, Literal, Protocol, Unpack

from participant_state_validation import ParticipantMap, validate_participant_maps

if TYPE_CHECKING:
    from combat_participant import CombatParticipant
    from combat_state import CombatState
    from encounter_action_registry import DiscoveryDeps, EncounterActions
    from encounter_effect_registry import EncounterEffects
    from encounter_family_content import CreatureRules
    from encounter_state_registry import EncounterMaintenance, PersistedCondition
    from encounter_turn_registry import EncounterTurns
    from session_data import SessionData

Facts = dict | None
Receipt = dict[str, Facts]
DepartureGuard = Callable[[dict[str, dict], str], None]
SnapshotValidator = Callable[["CombatState"], None]
EndStage = Literal["before_settlement", "after_settlement"]
StartStage = Literal["before_scene", "after_scene"]


class CheckData(Protocol):
    def __call__(self, session: SessionData, player: dict, *, queries) -> Awaitable[dict]: ...


class Preflight(Protocol):
    def __call__(self, session, *, queries) -> Awaitable[dict | None]: ...


class Start(Protocol):
    def __call__(
        self, session, state: CombatState, retained: dict | None, *, mutations, queries, conn
    ) -> Awaitable[Facts]: ...


class End(Protocol):
    def __call__(self, session, state: CombatState, outcome: str, *, mutations, queries, conn) -> Awaitable[None]: ...


class SceneFacts(Protocol):
    def __call__(self, state: CombatState, *, queries, conn) -> Awaitable[Facts]: ...


class LocationFacts(Protocol):
    def __call__(
        self, session: SessionData, *, queries, content, location_id: str, location: dict
    ) -> Awaitable[Facts]: ...


class Arrival(Protocol):
    def __call__(self, session, *, queries, location_id: str, location: dict) -> Awaitable[Receipt]: ...


class Entry(Protocol):
    def __call__(
        self,
        session,
        previous_location_id: str,
        destination_id: str,
        destination_location: dict,
        member_ids: tuple[str, ...],
        *,
        queries,
        mutations,
        conn,
    ) -> Awaitable[None]: ...


@dataclass(frozen=True)
class EncounterFamily:
    key: str
    creature_rules: CreatureRules
    owner_id: str
    template_ids: tuple[str, ...]
    lifecycle_priority: int
    legacy_keys: tuple[str, ...]
    preflight: Preflight
    initialize: SnapshotValidator
    start: Start
    start_stage: StartStage
    start_priority: int
    initialize_priority: int
    end: End
    end_stage: EndStage
    summary_label: str
    summary_priority: int
    validate: tuple[SnapshotValidator, ...]
    actions: EncounterActions
    legacy_participant_keys: Mapping[str, str] = field(default_factory=dict, hash=False)
    participant_mark: Callable[[dict], dict] | None = None
    validate_participant_mark: Callable[[dict, dict, int], None] | None = None
    turns: EncounterTurns | None = None
    effects: EncounterEffects | None = None
    early_validate: SnapshotValidator | None = None
    validate_record: Callable[[dict, dict | None], None] | None = None
    facts: Callable[[CombatState], Facts] | None = None
    scene_facts: SceneFacts | None = None
    location_facts: LocationFacts | None = None
    check_data: CheckData | None = None
    arrival: Arrival | None = None
    departure_guard: DepartureGuard | None = None
    entry: Entry | None = None
    settlement_facts: Callable[[CombatState, list[dict]], Facts] | None = None
    settlement_cue_required: bool = False
    declare_facts: bool = False
    summarize_null: bool = False
    spatial_zone_kinds: tuple[str, ...] = ()
    tidewalker_area_kinds: tuple[str, ...] = ()
    legendary_resistance: bool = False
    hollow_reaction_subject: bool = False
    persisted_conditions: tuple[PersistedCondition, ...] = ()
    resurrection_flag_prefixes: tuple[str, ...] = ()
    maintenance: EncounterMaintenance | None = None


_families: dict[str, EncounterFamily] | None = None


def read_registrations(
    mapping: dict[str, str],
    owners: dict[str, str],
    templates: dict[str, tuple[str, ...]],
    rules: dict[str, CreatureRules],
) -> dict[str, EncounterFamily]:
    registrations: dict[str, EncounterFamily] = {}
    projection_owner: str | None = None
    terrain_owner: str | None = None
    if not mapping:
        raise ValueError("encounter_families produced no registrations")
    for key, module in mapping.items():
        family = import_module(module).register(
            owner_id=owners[key], template_ids=templates[key], creature_rules=rules[key]
        )
        if not isinstance(family, EncounterFamily) or family.key != key:
            raise ValueError(f"{module} did not register encounter family {key!r}")
        if (family.facts is None) == (family.scene_facts is None):
            raise ValueError(f"encounter family {key!r} requires one facts reader")
        if family.actions.spell_projection is not None:
            if projection_owner is not None:
                raise ValueError(f"Encounter families {projection_owner!r} and {key!r} both register spell projection")
            projection_owner = key
        if family.actions.terrain is not None:
            if terrain_owner is not None:
                raise ValueError(f"Encounter families {terrain_owner!r} and {key!r} both register terrain")
            terrain_owner = key
        registrations[key] = family
    return dict(sorted(registrations.items(), key=lambda entry: entry[1].lifecycle_priority))


def install(registrations: dict[str, EncounterFamily]) -> None:
    global _families
    _families = registrations


def is_loaded() -> bool:
    return _families is not None


def _installed() -> dict[str, EncounterFamily]:
    if _families is None:
        raise RuntimeError("Encounter families have not been loaded")
    return _families


def installed_families() -> list[EncounterFamily]:
    return list(_installed().values())


async def location_facts(session: SessionData, *, queries, content, location_id: str, location: dict) -> Receipt:
    return {
        family.key: await family.location_facts(
            session, queries=queries, content=content, location_id=location_id, location=location
        )
        for family in _installed().values()
        if family.location_facts is not None
    }


def require_departure(players: dict[str, dict], destination_id: str) -> None:
    for family in _installed().values():
        if family.departure_guard is not None:
            family.departure_guard(players, destination_id)


async def enter(
    session,
    previous_location_id: str,
    destination_id: str,
    destination_location: dict,
    member_ids: tuple[str, ...],
    *,
    queries,
    mutations,
    conn,
) -> None:
    for family in _installed().values():
        if family.entry is not None:
            await family.entry(
                session,
                previous_location_id,
                destination_id,
                destination_location,
                member_ids,
                queries=queries,
                mutations=mutations,
                conn=conn,
            )


def family_creature_rules() -> dict[str, CreatureRules]:
    return {key: family.creature_rules for key, family in _installed().items()}


def named_owner_ids() -> frozenset[str]:
    return frozenset(family.owner_id for family in _installed().values())


def is_family_owner(key: str, creature_id: str | None) -> bool:
    family = _installed().get(key)
    return family is not None and family.owner_id == creature_id


def creature_rules(key: str) -> CreatureRules:
    return _installed()[key].creature_rules


def family_template_ids(key: str) -> tuple[str, ...]:
    return _installed()[key].template_ids


def scene_template_id(key: str) -> str:
    templates = family_template_ids(key)
    if not templates:
        raise ValueError(f"Missing encounter template for family {key!r}")
    return templates[0]


def is_hollow_reaction_subject(actor: CombatParticipant) -> bool:
    return any(
        family.hollow_reaction_subject and family.owner_id == actor.creature_id for family in _installed().values()
    )


def action_families() -> list[EncounterFamily]:
    return sorted(_installed().values(), key=lambda family: family.actions.priority)


def action_registrations() -> tuple[EncounterActions, ...]:
    return tuple(family.actions for family in action_families())


async def discover(session: SessionData, skill: str, target: str, **deps: Unpack[DiscoveryDeps]) -> str | None:
    for family in action_families():
        role = family.actions.discovery
        if role is None:
            continue
        reserved = role.reserved_targets(session.combat_state)
        if reserved is None:
            continue
        investigation = role.investigation
        if investigation is not None and target.startswith(investigation.prefix):
            return await investigation.run(session, skill, target, **deps)
        search = family.actions.search
        assert search is not None
        if target in reserved or target == search.target:
            from livekit.agents.llm import ToolError

            raise ToolError(role.refusal)
    return None


async def check_data(session: SessionData, player: dict, *, queries) -> dict:
    for family in installed_families():
        if family.check_data is not None:
            player = await family.check_data(session, player, queries=queries)
    return player


def turn_registrations() -> tuple[EncounterTurns, ...]:
    return tuple(family.turns for family in _installed().values() if family.turns is not None)


def spatial_zone_kinds() -> tuple[str, ...]:
    return tuple(kind for family in _installed().values() for kind in family.spatial_zone_kinds)


def tidewalker_area_kinds() -> tuple[str, ...]:
    return tuple(kind for family in _installed().values() for kind in family.tidewalker_area_kinds)


def grants_legendary_resistance(actor: CombatParticipant) -> bool:
    return any(family.legendary_resistance and family.owner_id == actor.creature_id for family in _installed().values())


def effect_registrations() -> tuple[EncounterEffects, ...]:
    return tuple(family.effects for family in _installed().values() if family.effects is not None)


@dataclass
class EncounterEntry:
    retained: dict[EncounterFamily, dict | None]

    def initialize(self, state: CombatState) -> None:
        for family in sorted(self.retained, key=lambda hook: hook.initialize_priority):
            family.initialize(state)

    def start_hook(self, state: CombatState, stage: StartStage) -> EncounterFamily | None:
        return min(
            (
                family
                for family in self.retained
                if family.start_stage == stage and family_record(state, family.key) is not None
            ),
            key=lambda family: family.start_priority,
            default=None,
        )


async def prepare(session, enemies: list[dict], *, queries) -> EncounterEntry:
    families = _installed()
    selected = {families[enemy["encounter_family"]] for enemy in enemies if enemy.get("encounter_family") is not None}
    return EncounterEntry(
        {family: await family.preflight(session, queries=queries) for family in families.values() if family in selected}
    )


def family_record(state: CombatState | None, key: str) -> dict | None:
    return state.family_records.get(key) if state is not None else None


def produce_participant_marks(creature: dict, actor_id: str) -> dict[str, dict]:
    key = creature.get("encounter_family")
    if key is None:
        return {}
    family = _installed()[key]
    if family.participant_mark is None:
        return {}
    marks = {key: family.participant_mark(creature)}
    validate_participant_maps(
        {"id": actor_id, "creature_id": creature["id"], "family_marks": marks}, 1, participant_map
    )
    return marks


def participant_map() -> ParticipantMap:
    families = _installed()
    return ParticipantMap(
        field="family_marks",
        legacy_keys={
            key: migration for family in families.values() for key, migration in family.legacy_participant_keys.items()
        },
        owner_for=lambda key: families[key].validate_participant_mark,
        registry_name="encounter",
        legacy_error="Legacy participant key {key!r} for {actor!r}: apply migration {migration}",
        map_error="Invalid participant family marks for {actor!r}",
        owner_error="Unregistered participant mark {key!r} for {actor!r}",
        entry_error="Invalid participant mark {key!r} for {actor!r}",
    )


def load_records(data: dict) -> dict[str, dict]:
    families = _installed()
    for family in families.values():
        for key in family.legacy_keys:
            if key in data:
                raise ValueError(f"Legacy encounter record key {key!r}: apply migration 095")
    records = data.get("family_records", {})
    if not isinstance(records, dict):
        raise ValueError("Invalid encounter family records")
    for key, record in records.items():
        if key not in families:
            raise ValueError(f"Unregistered encounter record key {key!r}")
        if record is None:
            raise ValueError(f"Null encounter record for {key!r}")
    for family in families.values():
        if family.validate_record is not None:
            family.validate_record(data, records.get(family.key))
    return records


def validate_before_legendary(state: CombatState) -> None:
    for family in _installed().values():
        if family.early_validate is not None:
            family.early_validate(state)


def validate(state: CombatState) -> None:
    for family in _installed().values():
        for check in family.validate:
            check(state)


def entry_facts(state: CombatState, started: Receipt) -> Receipt:
    return {
        family.key: family.facts(state) if family.facts is not None else started.get(family.key)
        for family in _installed().values()
    }


def entry_summary(response: dict) -> list[str]:
    return [
        f"{family.summary_label}: {json.dumps(response[family.key])}"
        for family in sorted(_installed().values(), key=lambda hook: hook.summary_priority)
        if family.summarize_null or response[family.key]
    ]


async def _read_facts(family: EncounterFamily, state: CombatState, *, queries, conn) -> Facts:
    if family.facts is not None:
        return family.facts(state)
    assert family.scene_facts is not None
    return await family.scene_facts(state, queries=queries, conn=conn)


async def query_facts(state: CombatState | None, *, queries) -> Receipt:
    if state is None:
        return {}
    return {
        family.key: await _read_facts(family, state, queries=queries, conn=None)
        for family in installed_families()
        if family_record(state, family.key) is not None
    }


async def read_scene_facts(state: CombatState, *, queries, conn=None) -> Receipt:
    return {
        family.key: await family.scene_facts(state, queries=queries, conn=conn)
        for family in _installed().values()
        if family.scene_facts is not None
    }


def combat_facts(state: CombatState, *, declare: bool = False) -> Receipt:
    return {
        family.key: family.facts(state)
        for family in _installed().values()
        if family.facts is not None and (not declare or family.declare_facts)
    }


async def end(session, state: CombatState, outcome: str, stage: EndStage, *, mutations, queries, conn) -> None:
    for family in _installed().values():
        if family.end_stage == stage:
            await family.end(session, state, outcome, mutations=mutations, queries=queries, conn=conn)


async def settlement_facts(state: CombatState, loot_pool: list[dict], *, queries, conn) -> Receipt:
    result = {}
    for family in _installed().values():
        if family.settlement_facts is not None:
            result[family.key] = family.settlement_facts(state, loot_pool)
        else:
            result[family.key] = await _read_facts(family, state, queries=queries, conn=conn)
    return result


def settlement_response(end_data: dict) -> tuple[Receipt, list[str]]:
    facts = {key: end_data.get(key) for key in _installed()}
    cues = []
    for key, family in _installed().items():
        if details := facts[key]:
            if family.settlement_cue_required:
                cues.append(details["cue"])
            elif cue := details.get("cue"):
                cues.append(cue)
    return facts, cues
