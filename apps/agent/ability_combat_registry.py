"""Dispatch pack-owned combat records and their effects."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from types import ModuleType
from typing import TYPE_CHECKING, Protocol

from ability_registry import installed_registrations

if TYPE_CHECKING:
    from asyncpg import Connection

    from check_resolution import D20CheckCore
    from combat_events import EventSink
    from combat_fate_rolls import PacketRolls
    from combat_participant import CombatParticipant
    from combat_state import CombatState
    from session_data import SessionData


class CombatAbilityRuntime(Protocol):
    def contacts(self, state: CombatState, mover: CombatParticipant, origin: dict, endpoint: dict) -> list[dict]: ...

    async def settle_entry(
        self,
        session: SessionData | None,
        state: CombatState,
        mover: CombatParticipant,
        contact: dict,
        progress: PacketRolls | None,
    ) -> dict | None: ...

    def freeze_source(self, state: CombatState, follower: CombatParticipant) -> None: ...

    async def wrap_effects(
        self,
        session: SessionData,
        state: CombatState,
        *,
        conn: Connection,
        mutations: ModuleType,
        queries: ModuleType,
        sink: EventSink,
    ) -> dict: ...

    def expire(self, state: CombatState) -> None: ...

    def facts(self, state: CombatState, effects: dict, *, terminal: bool = False) -> dict: ...

    def save_advantage(self, state: CombatState, ally_id: str) -> bool: ...


@dataclass(frozen=True)
class CombatAbility:
    validate: Callable[[dict, dict], None]
    runtime: Callable[[], CombatAbilityRuntime]


class ResumeContinuation(Protocol):
    async def __call__(
        self,
        session: SessionData,
        *,
        db_mod: ModuleType,
        queries: ModuleType,
        mutations: ModuleType,
        concentration_break_mod: ModuleType,
        kept: D20CheckCore | None = None,
    ) -> dict: ...


@dataclass(frozen=True)
class AbilityContinuation:
    validate: Callable[[dict, dict], None]
    pending: Callable[[CombatState, str | None], bool]
    clear: Callable[[CombatState, str], None]
    resume: ResumeContinuation


def _continuations() -> Iterator[AbilityContinuation]:
    for registration in installed_registrations():
        if registration.continuation is not None:
            yield registration.continuation


def continuation_pending(state: CombatState, actor_id: str | None = None) -> bool:
    return any(role.pending(state, actor_id) for role in _continuations())


def clear_continuations(state: CombatState, actor_id: str) -> None:
    for role in _continuations():
        role.clear(state, actor_id)


async def resume_continuation(
    session: SessionData,
    state: CombatState,
    *,
    db_mod: ModuleType,
    queries: ModuleType,
    mutations: ModuleType,
    concentration_break_mod: ModuleType,
    kept: D20CheckCore | None = None,
) -> dict:
    # Registry dispatch hides this route from the lock inventory's static walk, so the lock is checked here.
    if not session.combat_state_lock.locked():
        raise RuntimeError("A combat ability continuation resumes only under session.combat_state_lock")
    for role in _continuations():
        if role.pending(state, None):
            return await role.resume(
                session,
                db_mod=db_mod,
                queries=queries,
                mutations=mutations,
                concentration_break_mod=concentration_break_mod,
                kept=kept,
            )
    raise ValueError("No registered combat ability continuation is pending")


def restore_scene_records(state: CombatState, retained: CombatState) -> None:
    for registration in installed_registrations():
        if registration.restore_scene is not None:
            registration.restore_scene(state, retained)


def load_records(data: dict) -> dict[str, dict]:
    records = data.get("ability_records", {})
    if not isinstance(records, dict):
        raise ValueError("ability_records must be an object")
    owners = {reg.key: (reg.combat, reg.continuation) for reg in installed_registrations()}
    for key, record in records.items():
        validators = [role.validate for role in owners.get(key, ()) if role is not None]
        if not validators:
            raise ValueError(f"Unregistered combat ability record {key!r}")
        if not isinstance(record, dict):
            raise ValueError(f"Combat ability record {key!r} must be an object")
        try:
            for validate in validators:
                validate(record, data)
        except ValueError as exc:
            raise ValueError(f"Invalid combat ability record {key!r}: {exc}") from exc
    return records


def _runtimes(state: CombatState, effects: dict | None = None) -> Iterator[tuple[str, CombatAbilityRuntime]]:
    for reg in installed_registrations():
        if reg.combat is not None and (
            reg.key in state.ability_records or (effects is not None and reg.key in effects)
        ):
            yield reg.key, reg.combat.runtime()


def movement_contacts(state: CombatState, actor: CombatParticipant, origin: dict, destination: dict) -> list[dict]:
    return [
        {**contact, "ability_key": key}
        for key, runtime in _runtimes(state)
        for contact in runtime.contacts(state, actor, origin, destination)
    ]


async def settle_contact(
    session: SessionData | None,
    state: CombatState,
    actor: CombatParticipant,
    contact: dict,
    progress: PacketRolls | None,
) -> dict | None:
    key = contact.get("ability_key")
    for owner, runtime in _runtimes(state):
        if owner == key:
            return await runtime.settle_entry(session, state, actor, contact, progress)
    raise ValueError(f"Unknown combat ability contact owner {key!r}")


def participant_departing(state: CombatState, actor: CombatParticipant) -> None:
    for _, runtime in _runtimes(state):
        runtime.freeze_source(state, actor)


async def wrap_effects(
    session: SessionData,
    state: CombatState,
    *,
    conn: Connection,
    mutations: ModuleType,
    queries: ModuleType,
    sink: EventSink,
) -> dict[str, dict]:
    return {
        key: effects
        for key, runtime in _runtimes(state)
        if (
            effects := await runtime.wrap_effects(
                session, state, conn=conn, mutations=mutations, queries=queries, sink=sink
            )
        )
    }


def expire(state: CombatState) -> None:
    for _, runtime in _runtimes(state):
        runtime.expire(state)


def facts(state: CombatState, effects: dict, *, terminal: bool = False) -> dict[str, dict]:
    return {
        key: runtime.facts(state, effects.get(key, {}), terminal=terminal)
        for key, runtime in _runtimes(state, effects)
        if not terminal or key in effects
    }


def save_advantage(state: CombatState | None, ally_id: str) -> bool:
    return state is not None and any(runtime.save_advantage(state, ally_id) for _, runtime in _runtimes(state))
