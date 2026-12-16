"""Register the rider episode's scene roles."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from scene_encounter_registry import SceneEncounter

if TYPE_CHECKING:
    from types import ModuleType

    from asyncpg import Connection, Pool

    from combat_events import EventSink
    from combat_state import CombatState
    from first_episode import PendingEpisode
    from scene_encounter_registry import SceneFinish, SceneWarmContext
    from session_data import SessionData


def register() -> SceneEncounter:
    return SceneEncounter(
        "first_episode",
        owns,
        settle=settle,
        finish=finish,
        arrival=enter,
        warm_context=warm_context,
        hint=hint_scene,
        whisper_candidates=whisper_candidates,
        whisper_delivered=whisper_delivered,
    )


def owns(state: CombatState) -> bool:
    from first_episode import ENCOUNTER, INFIRMARY

    return state.encounter_id == ENCOUNTER and state.location_id == INFIRMARY


async def settle(
    session: SessionData, state: CombatState, *, conn: Connection, sink: EventSink
) -> PendingEpisode | None:
    import first_episode

    return await first_episode.settle(session, state, conn=conn, sink=sink)


def finish(session: SessionData, pending: object) -> SceneFinish | None:
    import first_episode

    return first_episode.finish(session, cast("PendingEpisode | None", pending))


async def enter(session: SessionData) -> None:
    import first_episode

    await first_episode.enter(session)


async def warm_context(player_id: str, queries: ModuleType) -> SceneWarmContext:
    import first_episode

    return await first_episode.warm_context(player_id, queries)


def hint_scene(scene_cache: dict[str, dict], context: SceneWarmContext, location_id: str) -> dict | None:
    import first_episode

    return first_episode.hint_scene(scene_cache, context, location_id)


async def whisper_candidates(pool: Pool) -> set[str]:
    import first_episode

    return await first_episode.whisper_candidates(pool)


async def whisper_delivered(player_id: str, mutations: ModuleType) -> None:
    import first_episode

    await first_episode.whisper_delivered(player_id, mutations)
