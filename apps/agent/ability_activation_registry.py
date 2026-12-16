"""Registered activation, roll intervention and patron tool roles."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from types import ModuleType
from typing import TYPE_CHECKING, Protocol

from ability_registry import installed, installed_registrations

if TYPE_CHECKING:
    from asyncpg import Connection
    from livekit.agents.voice import RunContext

    from roll_interventions import Keep, RollChoices
    from session_data import SessionData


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
class DirectActivation:
    ability_ids: tuple[str, ...]
    activate: Callable[[RunContext[SessionData], str | None, list[str] | None, str | None], Awaitable[str]]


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
        relationship_queries: ModuleType,
        content: ModuleType,
    ) -> str: ...

    async def prepare(
        self, player: dict, player_id: str, npc_id: str, session_id: str, skill: str, base_dc: int
    ) -> SocialForecastEffect | None: ...


def roll_intervention_for(ability_id: str | None) -> RollIntervention | None:
    registrations = installed()
    registration = (
        registrations.interventions.get(ability_id) if registrations is not None and ability_id is not None else None
    )
    return registration.roll_intervention if registration is not None else None


def roll_interventions() -> Iterable[RollIntervention]:
    for registration in installed_registrations():
        if registration.roll_intervention is not None:
            yield registration.roll_intervention


def direct_activation_for(ability_id: str) -> DirectActivation | None:
    registrations = installed()
    owner = registrations.direct_activations.get(ability_id) if registrations is not None else None
    return owner.direct_activation if owner is not None else None


def social_forecast() -> SocialForecast | None:
    registrations = installed()
    owner = registrations.forecast_owner if registrations is not None else None
    if owner is None:
        return None
    assert owner.social_forecast is not None
    return owner.social_forecast()


async def project_patron_abilities(session: SessionData, player: dict, result: dict) -> None:
    for registration in installed_registrations():
        if registration.patron_query is not None:
            await registration.patron_query(session, player, result)


def registered_recharge_state(ability_id: str, player: dict) -> tuple[dict, dict] | None:
    registrations = installed()
    owner = registrations.recharge_owners.get(ability_id) if registrations is not None else None
    return owner.recharge_states[ability_id](player) if owner is not None else None
