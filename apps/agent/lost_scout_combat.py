"""Register the Lost Scout's exploration and combat roles."""

from __future__ import annotations

from typing import TYPE_CHECKING

from scene_encounter_registry import DiscoveryResult, SceneEncounter

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from types import ModuleType

    from asyncpg import Connection

    from combat_state import CombatState
    from lost_scout_scene import Record
    from session_data import SessionData


def register() -> SceneEncounter:
    return SceneEncounter(
        "lost_scout",
        owns,
        start=start,
        residue=residue,
        end=end,
        discovery=discover,
        choice=choose,
        departure=depart,
        npc_facts=npc_facts,
        scene_facts=facts,
    )


def owns(state: CombatState) -> bool:
    import lost_scout_scene as scene

    return state.encounter_id == scene.SCOUT and state.location_id == scene.INNER


async def locked_record(session: SessionData, *, queries: ModuleType, conn: Connection) -> Record:
    import lost_scout_scene as scene

    player = await queries.get_player(session.primary_player_id, conn=conn, for_update=True)
    return scene.read(player)


async def start(
    session: SessionData, state: CombatState, *, mutations: ModuleType, queries: ModuleType, conn: Connection
) -> None:
    from livekit.agents.llm import ToolError

    import lost_scout_scene as scene

    actor_id = session.acting_player_id
    record = await locked_record(session, queries=queries, conn=conn)
    if record["cleared"]:
        raise ToolError("The Lost Scout has already been defeated.")
    session.validate_acting_player(actor_id)
    record["outcome"] = "fought"
    await scene.write(session.primary_player_id, record, mutations=mutations, conn=conn)


async def residue(
    session: SessionData, state: CombatState, *, mutations: ModuleType, queries: ModuleType, conn: Connection
) -> str | None:
    import db_content_queries
    import lost_scout_scene as scene

    record = await locked_record(session, queries=queries, conn=conn)
    if record["residue_delivered"]:
        return None
    cue = await scene.scene_text(db_content_queries, "residue", conn=conn)
    record["residue_delivered"] = True
    await scene.write(session.primary_player_id, record, mutations=mutations, conn=conn)
    return cue


async def end(
    session: SessionData,
    state: CombatState,
    outcome: str,
    combat_cleared: bool,
    *,
    mutations: ModuleType,
    queries: ModuleType,
    conn: Connection,
) -> None:
    import lost_scout_scene as scene

    cleared = outcome == "victory" and combat_cleared
    if not cleared and outcome != "fled":
        return
    record = await locked_record(session, queries=queries, conn=conn)
    if cleared:
        record["cleared"] = True
    else:
        record["outcome"] = "fled"
    await scene.write(session.primary_player_id, record, mutations=mutations, conn=conn)


async def discover(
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
) -> DiscoveryResult:
    import lost_scout_scene as scene

    return await scene.discover(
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
    import lost_scout_scene as scene

    return await scene.choose(
        session, choice_id, option, db_mod=db_mod, queries=queries, content=content, mutations=mutations
    )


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
    import lost_scout_scene as scene

    await scene.depart(
        session, previous_location_id, destination_id, member_ids, queries=queries, mutations=mutations, conn=conn
    )


async def npc_facts(session: SessionData, npc_id: str, npc: dict, narration: dict, *, queries: ModuleType) -> None:
    import lost_scout_scene as scene

    await scene.npc_facts(session, npc_id, npc, narration, queries=queries)


async def facts(session: SessionData, location_id: str, *, queries: ModuleType, content: ModuleType) -> dict | None:
    import lost_scout_scene as scene

    return await scene.facts(session, location_id, queries=queries, content=content)
