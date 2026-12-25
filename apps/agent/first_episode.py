"""The persisted rider receipt owns first-episode entry, hints, settlement and whispers."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

import db
import db_content_queries
import db_mutations
import db_queries
import db_quest_queries
import event_types as E
from asset_utils import compute_item_image_url
from bg_speech import SpeechPriority
from combat_events import EventSink
from first_episode_registration_ids import FRAGMENT, QUEST, SCENE
from inventory_refresh import inventory_payload
from onboarding_tools import ONBOARDING_COMPLETE
from player_flag_effect import FIRST_EPISODE_WHISPER_SENT
from quest_authority import PendingQuest, advance_quest_db
from quest_completion import finish_quest
from scene_encounter_registry import SceneFinish, SceneWarmContext
from session_data import CombatState, SessionData
from tool_support import build_item_acquired_payload

if TYPE_CHECKING:
    from types import ModuleType

    from asyncpg import Pool


@dataclass
class PendingEpisode:
    quest: PendingQuest | None
    aftermath: str


async def enter(session: SessionData) -> None:
    pid = session.primary_player_id
    async with db.transaction() as conn:
        player = await db_queries.get_player(pid, conn=conn, for_update=True)
        if player is None:
            raise RuntimeError(f"First episode player {pid!r} is missing")
        flags = player.get("flags", {})
        if flags.get("onboarding_beat") != ONBOARDING_COMPLETE or "first_episode" in flags:
            return
        if await db_quest_queries.get_active_player_quests(pid, conn=conn):
            return
        scene = await db_content_queries.get_scene(SCENE)
        if not scene or not scene.get("instructions", "").strip():
            raise RuntimeError("The rider scene has no usable instructions")
        await db_mutations.set_player_flag(pid, "first_episode", "rider", conn=conn)
    assert session.background is not None
    session.background._queue_speech(SpeechPriority.CRITICAL, scene["instructions"])


async def warm_context(player_id: str, queries: ModuleType) -> SceneWarmContext:
    phase = await queries.get_player_flag_value(player_id, "first_episode")
    return SceneWarmContext((SCENE,) if phase == "rider" else (), phase)


def hint_scene(scene_cache: dict[str, dict], context: SceneWarmContext, location_id: str) -> dict | None:
    if context.state == "rider":
        return scene_cache.get(SCENE)
    return None


async def whisper_candidates(pool: Pool) -> set[str]:
    rows = await pool.fetch(
        """
        SELECT player_id FROM players
        WHERE data->'flags'->>'first_episode' = 'complete'
          AND NOT COALESCE((data->'flags'->>'first_episode_whisper_sent')::boolean, FALSE)
          AND COALESCE((data->'divine_favor'->>'last_whisper_level')::int, 0) = 0
        """
    )
    return {row["player_id"] for row in rows}


async def whisper_delivered(player_id: str, mutations: ModuleType) -> None:
    await mutations.set_player_flag(player_id, FIRST_EPISODE_WHISPER_SENT, True)


async def settle(session: SessionData, cs: CombatState, *, conn, sink: EventSink) -> PendingEpisode | None:
    pid = session.primary_player_id
    # Different sessions can finish different combat rows for the same saved episode.
    await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", f"first_episode:{pid}")
    if await db_quest_queries.get_player_flag_value(pid, "first_episode", conn=conn) != "rider":
        return None
    scene = await db_content_queries.get_scene(SCENE)
    if scene is None:
        raise RuntimeError("The first episode rider scene is missing")
    aftermath = scene["aftermath"]
    pending = None
    if await db_quest_queries.get_player_quest(pid, QUEST, conn=conn) is None:
        pending = await advance_quest_db(session, QUEST, 0, conn=conn, engine_start=True)
        for event_type, payload in pending.events:
            await sink.emit(session.room, event_type, payload, event_bus=session.event_bus)
    item = await db_content_queries.get_item(FRAGMENT)
    if item is None:
        raise RuntimeError("The first episode fragment is missing")
    await db_mutations.add_inventory_item(pid, FRAGMENT, 1, tainted=False, conn=conn)
    await db_mutations.set_player_flag(pid, "first_episode", "complete", conn=conn)
    await sink.emit(
        session.room,
        E.ITEM_ACQUIRED,
        build_item_acquired_payload(
            item,
            item_id=FRAGMENT,
            image_url=compute_item_image_url(item),
            quantity=1,
            source="first_episode",
            player_id=pid,
        ),
        event_bus=session.event_bus,
    )
    await sink.emit(
        session.room, E.INVENTORY_UPDATED, await inventory_payload(pid, conn=conn), event_bus=session.event_bus
    )
    return PendingEpisode(pending, aftermath)


def finish(session: SessionData, pending: PendingEpisode | None) -> SceneFinish | None:
    if pending is None:
        return None
    quest = finish_quest(session, pending.quest) if pending.quest is not None else None
    session.record_item_found(session.primary_player_id, "Veil Fragment")
    cue = pending.aftermath
    if quest is not None and (authored := quest.get("authored_events")):
        cue = f"{cue} {json.dumps(authored)}"
    return SceneFinish(
        facts={"item_id": FRAGMENT, "quest": quest, "first_episode": "complete", "aftermath": pending.aftermath},
        cue=cue,
    )
