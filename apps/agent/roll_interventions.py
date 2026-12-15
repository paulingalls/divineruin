"""Hold a d20 result for registered roll choices and resume its original operation."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from types import ModuleType
from typing import TYPE_CHECKING, Literal, Protocol, TypeVar
from uuid import uuid4

if TYPE_CHECKING:
    from asyncpg import Connection

    from session_data import SessionData

# LiveKit folds a nullable multi-value Literal into an enum containing null, which strict schemas reject.
Keep = Literal["original"] | Literal["reroll"]


class RollChoices(Protocol):
    def choices(self, roller_id: str, die: int | None = None) -> dict[str, tuple[str, ...]]: ...


@dataclass(frozen=True)
class _MergedChoices:
    sources: tuple[RollChoices, ...]

    def choices(self, roller_id: str, die: int | None = None) -> dict[str, tuple[str, ...]]:
        abilities: dict[str, tuple[str, ...]] = {}
        for source in self.sources:
            abilities.update(source.choices(roller_id, die))
        return abilities


async def candidates(
    session: "SessionData",
    *,
    queries: ModuleType | None = None,
    conn: "Connection | None" = None,
    roller: tuple[str, dict] | None = None,
) -> RollChoices:
    from ability_activation_registry import roll_interventions

    sources = []
    for role in roll_interventions():
        if queries is None:
            import db_queries

            queries = db_queries
        sources.append(await role.candidates(session, queries=queries, conn=conn, roller=roller))
    return _MergedChoices(tuple(sources))


@dataclass(frozen=True)
class Resumed:
    facts: dict
    paused: bool = False
    handoff: tuple | None = None

    def tool_result(self) -> str | tuple:
        return self.handoff if self.handoff is not None else json.dumps(self.facts)


@dataclass
class FateOffer:
    id: str
    kind: str
    roller_id: str
    die: int
    total: int
    abilities: dict[str, tuple[str, ...]]
    reroll: Callable[[], tuple[int, int, Callable[[], Awaitable[Resumed]]]]
    original: Callable[[], Awaitable[Resumed]]
    flip: Callable[[int], Callable[[], Awaitable[Resumed]]]
    accepted_flip: Callable[[], Awaitable[Resumed]] | None = None
    accepted_by: str | None = None
    rerolled: tuple[int, int, Callable[[], Awaitable[Resumed]]] | None = None

    def response(self) -> dict:
        followers = tuple(dict.fromkeys(actor for actors in self.abilities.values() for actor in actors))
        return {
            "fate_offer": {
                "offer_id": self.id,
                "roll_kind": self.kind,
                "roller_id": self.roller_id,
                "die": self.die,
                "total": self.total,
                "eligible_followers": followers,
                "abilities": [
                    {"id": ability_id, "eligible_followers": actors} for ability_id, actors in self.abilities.items()
                ],
            },
            "dm_cue": (
                "Tell the eligible followers the die and total. Voice the listed choices and wait for their answer. "
                "Any other tool call, including query_info, lets the original stand."
            ),
        }


T = TypeVar("T")


def make_offer(
    kind: str,
    roller_id: str,
    original: T,
    candidates: RollChoices,
    *,
    numbers: Callable[[T], tuple[int, int]],
    reroll: Callable[[], T],
    flip: Callable[[int], T],
    resume: Callable[[T], Awaitable[Resumed]],
) -> FateOffer | None:
    die, total = numbers(original)
    abilities = candidates.choices(roller_id, die)
    if not abilities:
        return None

    def show_reroll():
        rolled = reroll()
        die, total = numbers(rolled)
        return die, total, lambda: resume(rolled)

    def replace_face(face: int):
        result = flip(face)
        return lambda: resume(result)

    return FateOffer(
        uuid4().hex, kind, roller_id, die, total, abilities, show_reroll, lambda: resume(original), replace_face
    )


def effects_committed(session: "SessionData") -> None:
    """Retire the executing offer before post-commit publication can fail."""
    session.fate_offer = None


def cancel(session: "SessionData", reason: str) -> Resumed:
    effects_committed(session)
    return Resumed({"outcome": "cancelled", "reason": reason})


async def settle(session: "SessionData", keep: Keep = "original") -> Resumed:
    offer = session.fate_offer
    assert offer is not None
    apply = offer.accepted_flip or offer.original
    if keep == "reroll":
        assert offer.rerolled is not None
        apply = offer.rerolled[2]
    result = await apply()
    if session.fate_offer is offer:
        session.fate_offer = None
    return result
