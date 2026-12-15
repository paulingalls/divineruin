"""Register the rider episode's combat settlement roles."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from scene_encounter_registry import SceneEncounter

if TYPE_CHECKING:
    from asyncpg import Connection

    from combat_events import EventSink
    from combat_state import CombatState
    from first_episode import PendingEpisode
    from session_data import SessionData


def register() -> SceneEncounter:
    return SceneEncounter("first_episode", owns, settle=settle, finish=finish)


def owns(state: CombatState) -> bool:
    from first_episode import ENCOUNTER, INFIRMARY

    return state.encounter_id == ENCOUNTER and state.location_id == INFIRMARY


async def settle(
    session: SessionData, state: CombatState, *, conn: Connection, sink: EventSink
) -> PendingEpisode | None:
    import first_episode

    return await first_episode.settle(session, state, conn=conn, sink=sink)


def finish(session: SessionData, pending: object) -> dict | None:
    import first_episode

    return first_episode.finish(session, cast("PendingEpisode | None", pending))
