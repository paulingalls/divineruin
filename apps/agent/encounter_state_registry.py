"""Persisted player conditions and maintenance hooks supplied by encounter families."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from encounter_registry import installed_families

if TYPE_CHECKING:
    from session_data import SessionData

MAINTENANCE_INTERVAL = 30.0


class ClearCondition(Protocol):
    def __call__(self, player_ids: list[str], location_id: str, *, conn: Any) -> Awaitable[None]: ...


class AdvanceMaintenance(Protocol):
    def __call__(self, sd: SessionData, now: Callable[[], float], *, checkpoint_only: set[str]) -> Awaitable[str]: ...


@dataclass(frozen=True)
class PersistedCondition:
    name: str
    read: Callable[[dict, str, str], object | None]
    clear: ClearCondition


@dataclass(frozen=True)
class EncounterMaintenance:
    advance: AdvanceMaintenance
    fallback_interval: float


def _conditions() -> Iterator[PersistedCondition]:
    for family in installed_families():
        yield from family.persisted_conditions


def persisted_conditions(player: dict, player_id: str, location_id: str) -> set[str]:
    return {condition.name for condition in _conditions() if condition.read(player, player_id, location_id) is not None}


async def clear_condition(name: str, player_id: str, location_id: str, *, conn: Any) -> None:
    for condition in _conditions():
        if condition.name == name:
            await condition.clear([player_id], location_id, conn=conn)


def resurrection_flag_prefixes() -> tuple[str, ...]:
    return tuple(prefix for family in installed_families() for prefix in family.resurrection_flag_prefixes)


def _maintenance() -> Iterator[EncounterMaintenance]:
    return (family.maintenance for family in installed_families() if family.maintenance is not None)


def maintenance_interval() -> float:
    return min([MAINTENANCE_INTERVAL, *(tick.fallback_interval for tick in _maintenance())])


async def advance(sd: SessionData, now: Callable[[], float], *, checkpoint_only: set[str]) -> str:
    facts = []
    for tick in _maintenance():
        if fact := await tick.advance(sd, now, checkpoint_only=checkpoint_only):
            facts.append(fact)
    return " ".join(facts)
