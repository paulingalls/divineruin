"""Admit pack-owned scene encounters and dispatch their registered roles."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from importlib import import_module
from typing import TYPE_CHECKING, Protocol, cast

from encounter_places import AtPlace, validate_place
from world_schema import ContentSchemaError, validate_world_row

if TYPE_CHECKING:
    from types import ModuleType

    from asyncpg import Connection, Pool

    from combat_events import EventSink
    from combat_state import CombatState
    from session_data import SessionData


class SceneStart(Protocol):
    async def __call__(
        self, session: SessionData, state: CombatState, *, mutations: ModuleType, queries: ModuleType, conn: Connection
    ) -> None: ...


class SceneResidue(Protocol):
    async def __call__(
        self, session: SessionData, state: CombatState, *, mutations: ModuleType, queries: ModuleType, conn: Connection
    ) -> str | None: ...


class SceneEnd(Protocol):
    async def __call__(
        self,
        session: SessionData,
        state: CombatState,
        outcome: str,
        combat_cleared: bool,
        *,
        mutations: ModuleType,
        queries: ModuleType,
        conn: Connection,
    ) -> None: ...


class SceneSettle(Protocol):
    async def __call__(
        self, session: SessionData, state: CombatState, *, conn: Connection, sink: EventSink
    ) -> object: ...


@dataclass(frozen=True)
class DiscoveryResult:
    elements: list[dict]
    receipt: dict | None = None
    terminal: bool = False


class SceneDiscovery(Protocol):
    async def __call__(
        self,
        session: SessionData,
        location: dict,
        player: dict,
        skill: str,
        target: str,
        result: DiscoveryResult,
        *,
        target_matches: Callable[[str, str], bool],
        db_mod: ModuleType,
        queries: ModuleType,
        mutations: ModuleType,
    ) -> DiscoveryResult: ...


class SceneChoice(Protocol):
    async def __call__(
        self,
        session: SessionData,
        choice_id: str,
        option: str,
        *,
        db_mod: ModuleType,
        queries: ModuleType,
        content: ModuleType,
        mutations: ModuleType,
    ) -> str | None: ...


class SceneDeparture(Protocol):
    async def __call__(
        self,
        session: SessionData,
        previous_location_id: str,
        destination_id: str,
        member_ids: Sequence[str],
        *,
        queries: ModuleType,
        mutations: ModuleType,
        conn: Connection,
    ) -> None: ...


class SceneNpcFacts(Protocol):
    async def __call__(
        self,
        session: SessionData,
        npc_id: str,
        npc: dict,
        narration: dict,
        *,
        queries: ModuleType,
        here: bool,
    ) -> None: ...


class SceneFacts(Protocol):
    async def __call__(
        self, session: SessionData, location_id: str, *, queries: ModuleType, content: ModuleType
    ) -> dict | None: ...


@dataclass(frozen=True)
class SceneWarmContext:
    scene_ids: tuple[str, ...]
    state: object


@dataclass(frozen=True)
class SceneFinish:
    facts: dict
    cue: str | None = None


@dataclass(frozen=True)
class SceneEncounter:
    key: str
    owns: Callable[[CombatState], bool]
    content_ids: Mapping[str, tuple[str, ...]]
    start: SceneStart | None = None
    residue: SceneResidue | None = None
    end: SceneEnd | None = None
    discovery: AtPlace[SceneDiscovery] | None = None
    choice: SceneChoice | None = None
    departure: AtPlace[SceneDeparture] | None = None
    npc_facts: SceneNpcFacts | None = None
    scene_facts: AtPlace[SceneFacts] | None = None
    settle: SceneSettle | None = None
    finish: Callable[[SessionData, object], SceneFinish | None] | None = None
    arrival: AtPlace[Callable[[SessionData], Awaitable[None]]] | None = None
    warm_context: Callable[[str, ModuleType], Awaitable[SceneWarmContext]] | None = None
    hint: AtPlace[Callable[[dict[str, dict], SceneWarmContext, str], dict | None]] | None = None
    whisper_candidates: Callable[[Pool], Awaitable[set[str]]] | None = None
    whisper_delivered: Callable[[str, ModuleType], Awaitable[None]] | None = None


@dataclass(frozen=True)
class SceneSettlement:
    registration: SceneEncounter
    pending: object


_installed: Mapping[str, SceneEncounter] | None = None


def admit_scene_encounters(row: object) -> dict[str, SceneEncounter]:
    validate_world_row("scene_encounters", "scene_encounters.json", "scene_encounters", row)
    admitted = {}
    for key, module in cast(dict[str, str], row).items():
        description = f"scene_encounters.json: registration {key!r} from module {module!r}"
        try:
            registration = import_module(module).register()
        except Exception as exc:
            raise ContentSchemaError(f"{description} could not load") from exc
        if not isinstance(registration, SceneEncounter):
            raise ContentSchemaError(f"{description} must return a SceneEncounter")
        if registration.key != key:
            raise ContentSchemaError(f"{description} returned key {registration.key!r}")
        if not callable(registration.owns):
            raise ContentSchemaError(f"{description} requires a callable owns")
        for role in ("arrival", "hint", "discovery", "departure", "scene_facts"):
            validate_place(getattr(registration, role), f"{description}.{role}", allow_tags=False)
        admitted[key] = registration
    return admitted


def install(registrations: Mapping[str, SceneEncounter]) -> None:
    global _installed
    _installed = registrations


def is_loaded() -> bool:
    return _installed is not None


def installed() -> Mapping[str, SceneEncounter]:
    if _installed is None:
        raise RuntimeError("Scene encounter catalog has not been loaded")
    return _installed


def owner(state: CombatState) -> SceneEncounter | None:
    matches = [registration for registration in installed().values() if registration.owns(state)]
    if len(matches) > 1:
        names = ", ".join(registration.key for registration in matches)
        raise ValueError(f"Multiple scene encounters claim {state.encounter_id!r}: {names}")
    return next(iter(matches), None)


async def settle(
    session: SessionData, state: CombatState, *, conn: Connection, sink: EventSink
) -> SceneSettlement | None:
    registration = owner(state)
    if registration is None:
        return None
    pending = None if registration.settle is None else await registration.settle(session, state, conn=conn, sink=sink)
    return SceneSettlement(registration, pending)


def finish(session: SessionData, settlement: SceneSettlement | None) -> tuple[dict[str, dict], list[str]]:
    if settlement is None or settlement.registration.finish is None:
        return {}, []
    result = settlement.registration.finish(session, settlement.pending)
    if result is None:
        return {}, []
    return {settlement.registration.key: result.facts}, [] if result.cue is None else [result.cue]


async def arrive(session: SessionData) -> None:
    for registration in installed().values():
        if (role := registration.arrival) and role.matches(session.location_id):
            await role.callback(session)


async def warm_contexts(player_id: str, queries: ModuleType) -> dict[str, SceneWarmContext]:
    return {
        registration.key: await registration.warm_context(player_id, queries)
        for registration in installed().values()
        if registration.warm_context is not None
    }


def hint_scene(scene_cache: dict[str, dict], contexts: Mapping[str, SceneWarmContext], location_id: str) -> dict | None:
    for key, context in contexts.items():
        registration = installed().get(key)
        if registration is not None and (role := registration.hint) and role.matches(location_id):
            scene = role.callback(scene_cache, context, location_id)
            if scene is not None:
                return scene
    return None


async def whisper_candidates(pool: Pool) -> dict[str, list[SceneEncounter]]:
    candidates: dict[str, list[SceneEncounter]] = {}
    for registration in installed().values():
        if registration.whisper_candidates is not None:
            for player_id in await registration.whisper_candidates(pool):
                candidates.setdefault(player_id, []).append(registration)
    return candidates


async def whisper_delivered(player_id: str, registrations: Sequence[SceneEncounter], mutations: ModuleType) -> None:
    for registration in registrations:
        if registration.whisper_delivered is not None:
            await registration.whisper_delivered(player_id, mutations)


async def residue(
    session: SessionData, state: CombatState, *, mutations: ModuleType, queries: ModuleType, conn: Connection
) -> dict[str, str]:
    registration = owner(state)
    if registration is None or registration.residue is None:
        return {}
    cue = await registration.residue(session, state, mutations=mutations, queries=queries, conn=conn)
    return {} if cue is None else {registration.key: cue}


async def discover(
    session: SessionData,
    location: dict,
    player: dict,
    skill: str,
    target: str,
    *,
    target_matches: Callable[[str, str], bool],
    db_mod: ModuleType,
    queries: ModuleType,
    mutations: ModuleType,
) -> DiscoveryResult:
    result = DiscoveryResult(location.get("hidden_elements", []))
    for registration in installed().values():
        if (role := registration.discovery) and role.matches(session.location_id):
            result = await role.callback(
                session,
                location,
                player,
                skill,
                target,
                result,
                target_matches=target_matches,
                db_mod=db_mod,
                queries=queries,
                mutations=mutations,
            )
            if result.terminal:
                break
    return result


async def choose(
    session: SessionData,
    choice_id: str,
    option: str,
    *,
    db_mod: ModuleType,
    queries: ModuleType,
    content: ModuleType,
    mutations: ModuleType,
) -> str | None:
    for registration in installed().values():
        if role := registration.choice:
            receipt = await role(
                session, choice_id, option, db_mod=db_mod, queries=queries, content=content, mutations=mutations
            )
            if receipt is not None:
                return receipt
    return None


async def depart(
    session: SessionData,
    previous_location_id: str,
    destination_id: str,
    member_ids: Sequence[str],
    *,
    queries: ModuleType,
    mutations: ModuleType,
    conn: Connection,
) -> None:
    if previous_location_id == destination_id:
        return
    for registration in installed().values():
        if (role := registration.departure) and role.matches(previous_location_id):
            await role.callback(
                session,
                previous_location_id,
                destination_id,
                member_ids,
                queries=queries,
                mutations=mutations,
                conn=conn,
            )


async def npc_facts(
    session: SessionData, npc_id: str, npc: dict, narration: dict, *, queries: ModuleType, here: bool
) -> None:
    for registration in installed().values():
        if role := registration.npc_facts:
            await role(session, npc_id, npc, narration, queries=queries, here=here)


async def scene_facts(
    session: SessionData, location_id: str, *, queries: ModuleType, content: ModuleType
) -> dict[str, dict]:
    facts = {}
    for registration in installed().values():
        if (role := registration.scene_facts) and role.matches(location_id):
            scene = await role.callback(session, location_id, queries=queries, content=content)
            if scene is not None:
                facts[registration.key] = scene
    return facts
