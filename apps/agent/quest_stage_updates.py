"""Quest objective projection and stage packets, including authored quest starts."""

import json

import aethos_clock
import db_quest_queries
import event_types as E
import npc_presence
import play_events
from content_retirement import is_retired
from guidance_ladder import stage_target_location
from quest_admission import require_quest_start
from quest_path import record_stage
from quest_world_effects import COMPANION_SHARE, quests_for_player
from session_data import SessionData


def record_primary_stage(session: SessionData, quest_id: str, name: str, stage: int, objective: str) -> None:
    if quest_id not in session.session_quests_progressed:
        session.session_quests_progressed.append(quest_id)
    session.record_event(f"Quest '{name}' advanced to stage {stage}")
    session.record_companion_memory(f"Quest '{name}' progressed to: {objective}")


async def stage_for_member(quest: dict, quest_id: str, stage_id: str, player_id: str, queries, conn) -> dict:
    stage = next(stage for stage in quest["stages"] if stage["id"] == stage_id)
    if COMPANION_SHARE in stage.get("completion_conditions", {}).get("options", {}):
        player = await queries.get_player(player_id, conn=conn)
        (own,) = quests_for_player(player, [{**quest, "quest_id": quest_id, "stages": [stage]}])
        stage = own["stages"][0]
    return stage


async def stage_packet(
    quest_id: str,
    quest: dict,
    stage_index: int,
    stage: dict,
    members: dict[str, dict],
    member_stages: dict[str, dict],
    primary_id: str,
    *,
    completed: bool,
    conn,
) -> dict:
    npc_locations = await npc_presence.quest_npc_locations(member_stages.values(), aethos_clock.now(), conn=conn)
    for pid, member_stage in member_stages.items():
        if (target := stage_target_location(member_stage, npc_locations)) is not None:
            members[pid]["target_location_id"] = target
    result = {
        "quest_id": quest_id,
        "quest_name": quest.get("name", quest_id),
        "new_stage": stage_index,
        "objective": stage.get("objective", ""),
        "members": members,
    }
    if completed:
        result["completed"] = True
    if (target := members.get(primary_id, {}).get("target_location_id")) is not None:
        result["target_location_id"] = target
    return result


@play_events.session_operation
async def start_event_quest(
    session: SessionData,
    quest_id: str,
    recipients: tuple[str, ...],
    events: list[tuple[str, dict]],
    *,
    conn,
    content,
    queries,
) -> dict | None:
    quest = await content.get_quest(quest_id, uncached_conn=conn)
    if quest is None:
        raise ValueError(f"Unknown authored quest start: {quest_id!r}")
    primary_progress = await db_quest_queries.get_player_quest(session.primary_player_id, quest_id, conn=conn)
    if primary_progress is None:
        await require_quest_start(
            session, quest_id, quest, conn=conn, content=content, queries=queries, engine_start=True
        )
    if is_retired(quest):
        return None
    stage = quest["stages"][0]
    members = {}
    stages = {}
    for pid in recipients:
        progress = record_stage(
            quest, None, player_id=pid, quest_id=quest_id, finished_id=None, primary_next=stage["id"]
        )
        inserted = await conn.fetchval(
            "INSERT INTO public.player_quests (player_id, quest_id, data) VALUES ($1, $2, $3) "
            "ON CONFLICT DO NOTHING RETURNING player_id",
            pid,
            quest_id,
            json.dumps(progress),
        )
        if inserted:
            await play_events.quest(conn, pid, quest_id, None, stage["id"])
            own = await stage_for_member(quest, quest_id, stage["id"], pid, queries, conn)
            stages[pid] = own
            members[pid] = {"stage_id": stage["id"], "objective": own.get("objective", "")}
    if not members:
        return None
    packet = await stage_packet(
        quest_id, quest, 0, stage, members, stages, session.primary_player_id, completed=False, conn=conn
    )
    events.append((E.QUEST_UPDATED, packet))
    return packet
