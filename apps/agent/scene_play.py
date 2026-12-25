"""Project authored scene entries and settle NPC reports through registered tools."""

import json
from types import ModuleType
from typing import TYPE_CHECKING

from livekit.agents.llm import ToolError

import event_rows
import scene_state
from db_exit_queries import load_exit_facts
from exit_policy import exit_allowed
from tool_preconditions import require_npc_present

if TYPE_CHECKING:
    from asyncpg import Connection

    from session_data import SessionData


async def eligible(session: SessionData, scene: dict, *, conn: Connection) -> bool:
    condition = scene["offer"]["condition"]
    facts = await load_exit_facts(sorted(session.present_member_ids), [condition], conn=conn)
    return exit_allowed(condition, facts, primary_id=session.primary_player_id)


async def offers(session: SessionData, location_id: str, *, db_mod: ModuleType) -> dict[str, dict]:
    if session.location_id != location_id or not (rows := event_rows.offers_at(location_id)):
        return {}
    pool = await db_mod.get_pool()
    offers = {}
    for scene in rows:
        state = await scene_state.read(session.primary_player_id, scene["id"], conn=pool)
        if not state.closed and await eligible(session, scene, conn=pool):
            offers[event_rows.scene_key(scene["id"])] = {
                "entry": {"mode": "combat", "encounter_id": scene["offer"]["encounter_id"]},
                "cue": scene["instructions"],
            }
    return offers


async def npc_facts(session: SessionData, npc: dict, narration: dict, *, db_mod: ModuleType, here: bool) -> None:
    if not (reports := npc.get("scene_reports")):
        return
    ((scene_id, lines),) = reports.items()
    state = await scene_state.read(session.primary_player_id, scene_id, conn=await db_mod.get_pool())
    if state.reported:
        narration["knowledge"].append(lines[state.reported])
    if here and state.outcome:
        narration["report_action"] = {"choice_id": event_rows.report_choice(scene_id), "option": "report"}


async def choose(
    session: SessionData, choice_id: str, option: str, *, db_mod: ModuleType, queries: ModuleType, content: ModuleType
) -> str | None:
    if (scene := event_rows.report_scene(choice_id)) is None:
        return None
    npc_id = scene["offer"]["reporter_id"]
    scene_id = scene["id"]
    if option != "report":
        raise ToolError("Use the report option to tell the NPC about the scene.")
    actor_id = session.acting_player_id
    primary_id = session.primary_player_id
    async with session.combat_state_lock:
        await require_npc_present(session.location_id, npc_id, queries=queries, content=content)
        npc = await content.get_npc(npc_id)
        if npc is None:
            raise ValueError(f"Missing scene reporter {npc_id}")
        lines = npc["scene_reports"][scene_id]
        async with db_mod.transaction() as conn:
            player = await queries.get_player(primary_id, conn=conn, for_update=True)
            if player is None:
                raise ValueError("Missing scene report owner")
            if player["location_id"] != session.location_id:
                raise ToolError("The party location changed. Refresh the scene before reporting.")
            state = await scene_state.read(primary_id, scene_id, conn=conn)
            if state.outcome is None:
                raise ToolError(f"There is no outcome to report for {scene['name']}.")
            session.validate_acting_player(actor_id)
            if state.reported != state.outcome:
                await scene_state.report(primary_id, scene_id, state.outcome, conn=conn)
    return json.dumps({"outcome": state.outcome, "response": lines[state.outcome]})
