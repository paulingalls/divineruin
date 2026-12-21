"""Dispatch discovery and check modifiers supplied by installed families."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, TypedDict, Unpack

from encounter_registry import action_families, installed_families

if TYPE_CHECKING:
    from check_resolution import SkillCheckResult
    from combat_state import CombatState
    from session_data import SessionData


@dataclass(frozen=True)
class DiscoveryRefusal:
    reason: str


class DiscoveryDeps(TypedDict):
    synergy_context: str
    queries: Any
    mutations: Any
    conditions_mutations: Any
    db_mod: Any
    publish_roll: Callable[[SessionData, SkillCheckResult], Awaitable[None]]


class Investigate(Protocol):
    def __call__(
        self,
        session: SessionData,
        skill: str,
        target: str,
        /,
        **deps: Unpack[DiscoveryDeps],
    ) -> Awaitable[str]: ...


@dataclass(frozen=True)
class DiscoveryInvestigation:
    prefix: str
    run: Investigate


@dataclass(frozen=True)
class EncounterDiscovery:
    reserved_targets: Callable[[CombatState | None], tuple[str, ...] | None]
    refusal: str
    investigation: DiscoveryInvestigation | None = None


class CheckData(Protocol):
    def __call__(self, session: SessionData, player: dict, *, queries) -> Awaitable[dict]: ...


async def discover(
    session: SessionData, skill: str, target: str, **deps: Unpack[DiscoveryDeps]
) -> str | DiscoveryRefusal | None:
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
            return DiscoveryRefusal(role.refusal)
    return None


async def check_data(session: SessionData, player: dict, *, queries) -> dict:
    for family in installed_families():
        if family.check_data is not None:
            player = await family.check_data(session, player, queries=queries)
    return player
