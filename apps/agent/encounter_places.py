"""Place ownership shared by catalog admission and live dispatch."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, fields
from types import ModuleType
from typing import TYPE_CHECKING, Any, Generic, Protocol, TypeVar

from world_schema import ContentSchemaError

if TYPE_CHECKING:
    from session_data import SessionData


Role = TypeVar("Role")


@dataclass(frozen=True)
class AtPlace(Generic[Role]):
    callback: Role
    ids: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()

    def matches(self, location_id: str, tags: Iterable[str] = ()) -> bool:
        return location_id in self.ids or not set(self.tags).isdisjoint(tags)


def validate_place(binding: object, label: str, *, allow_tags: bool) -> None:
    if binding is None:
        return
    if not isinstance(binding, AtPlace) or not callable(binding.callback):
        raise ContentSchemaError(f"{label}: expected a place binding with a callable")
    if binding.tags and not allow_tags:
        raise ContentSchemaError(f"{label}: scene tags are not allowed")
    for selectors in (binding.ids, binding.tags):
        if not isinstance(selectors, tuple) or any(
            not isinstance(value, str) or not value.strip() for value in selectors
        ):
            raise ContentSchemaError(f"{label}: expected tuples of nonblank place selectors")
    if not binding.ids and not binding.tags:
        raise ContentSchemaError(f"{label}: requires a place selector")


def deferred(load: Callable[[], ModuleType], name: str) -> Callable[..., Any]:
    """Keep runtime dependencies out of content admission."""

    def invoke(*args: Any, **kwargs: Any) -> Any:
        return getattr(load(), name)(*args, **kwargs)

    return invoke


class LocationFacts(Protocol):
    def __call__(
        self, session: SessionData, *, queries, content, location_id: str, location: dict
    ) -> Awaitable[dict | None]: ...


class Arrival(Protocol):
    def __call__(self, session, *, queries, location_id: str, location: dict) -> Awaitable[dict[str, dict | None]]: ...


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
class FamilyPlaces:
    location_facts: AtPlace[LocationFacts] | None = None
    departure_guard: AtPlace[Callable[[dict[str, dict], str], None]] | None = None
    entry: AtPlace[Entry] | None = None
    arrival: AtPlace[Arrival] | None = None

    def validate(self, label: str) -> None:
        for role in fields(self):
            validate_place(getattr(self, role.name), f"{label}.{role.name}", allow_tags=True)
