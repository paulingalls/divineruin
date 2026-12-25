"""Register the Lost Scout's exploration and combat roles."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

from encounter_places import AtPlace, deferred
from lost_scout_registration_ids import ENTRANCE, INNER, SCENE, SCOUT, TORIN
from scene_encounter_registry import SceneEncounter

if TYPE_CHECKING:
    from types import ModuleType

    from asyncpg import Connection

    from combat_state import CombatState
    from lost_scout_scene import Record
    from session_data import SessionData


def register() -> SceneEncounter:
    return SceneEncounter(
        "lost_scout",
        owns,
        {
            "locations": (
                ENTRANCE,
                INNER,
            ),
            "scenes": (SCENE,),
            "encounter_templates": (SCOUT,),
            "npcs": (TORIN,),
        },
        start=start,
        residue=residue,
        end=end,
        discovery=AtPlace(deferred(lambda: import_module("lost_scout_scene"), "discover"), ids=(ENTRANCE,)),
        choice=deferred(lambda: import_module("lost_scout_scene"), "choose"),
        departure=AtPlace(deferred(lambda: import_module("lost_scout_scene"), "depart"), ids=(INNER,)),
        npc_facts=deferred(lambda: import_module("lost_scout_scene"), "npc_facts"),
        scene_facts=AtPlace(deferred(lambda: import_module("lost_scout_scene"), "facts"), ids=(INNER,)),
    )


def owns(state: CombatState) -> bool:
    return state.encounter_id == SCOUT and state.location_id == INNER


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
