"""Admit pack-owned scene encounters and dispatch their registered roles."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from importlib import import_module
from typing import TYPE_CHECKING, Protocol, cast

from world_schema import ContentSchemaError, validate_world_row

if TYPE_CHECKING:
    from types import ModuleType

    from asyncpg import Connection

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
        self, session: SessionData, npc_id: str, npc: dict, narration: dict, *, queries: ModuleType
    ) -> None: ...


class SceneFacts(Protocol):
    async def __call__(
        self, session: SessionData, location_id: str, *, queries: ModuleType, content: ModuleType
    ) -> dict | None: ...


@dataclass(frozen=True)
class SceneEncounter:
    key: str
    owns: Callable[[CombatState], bool]
    start: SceneStart | None = None
    residue: SceneResidue | None = None
    end: SceneEnd | None = None
    discovery: SceneDiscovery | None = None
    choice: SceneChoice | None = None
    departure: SceneDeparture | None = None
    npc_facts: SceneNpcFacts | None = None
    scene_facts: SceneFacts | None = None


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


async def residue(
    session: SessionData, state: CombatState, *, mutations: ModuleType, queries: ModuleType, conn: Connection
) -> dict[str, str]:
    registration = owner(state)
    if registration is None or registration.residue is None:
        return {}
    cue = await registration.residue(session, state, mutations=mutations, queries=queries, conn=conn)
    return {} if cue is None else {registration.key: cue}
