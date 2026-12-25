"""Scene resolution and context-building tools for the DM agent."""

import asyncio
import json
import logging
from datetime import datetime

from livekit.agents.llm import ToolError, function_tool
from livekit.agents.voice import RunContext

import aethos_clock
import db_content_queries
import db_queries
import db_relationship_queries
import encounter_registry
import scene_encounter_registry
from db_errors import db_tool
from disposition import resolve_dispositions
from location_gates import Way, describe_gates
from market_prices import market_field
from npc_presence import describe_absences, project_refused_companion, reinvitation_facts
from quest_admission import quest_offers
from session_data import SessionData
from tool_support import (
    _location_for_narration,
    _npc_summary,
    _player_summary,
    _target_summary,
    _validate_id,
    location_for_period,
)
from weather import location_weather

logger = logging.getLogger("divineruin.tools")


def _resolve_scene_from_graph(scene_cache: dict[str, dict], quest: dict, current_stage: int) -> dict | None:
    """Look up scene from quest's scene_graph for the given stage."""
    for entry in quest.get("scene_graph", []):
        if current_stage in entry.get("stage_refs", []):
            return scene_cache.get(entry["scene_id"])
    return None


def get_active_scene_for_context(
    scene_cache: dict[str, dict],
    quest_cache: list[dict],
    location_data: dict | None,
) -> dict | None:
    """Resolve active scene: quest scene_graph first, then location default."""
    for quest in quest_cache:
        scene = _resolve_scene_from_graph(scene_cache, quest, quest.get("current_stage", 0))
        if scene:
            return scene
    if location_data:
        default_id = location_data.get("default_scene")
        if default_id:
            return scene_cache.get(default_id)
    return None


def detect_scene_transition(scene_cache: dict[str, dict], quest: dict, old_stage: int, new_stage: int) -> dict | None:
    """Detect scene transition using scene_graph + scene_cache."""
    if old_stage < 0:
        return None
    old_scene = _resolve_scene_from_graph(scene_cache, quest, old_stage)
    new_scene = _resolve_scene_from_graph(scene_cache, quest, new_stage)
    if old_scene is None or new_scene is None:
        return None
    if old_scene["id"] == new_scene["id"]:
        return None
    return {
        "old_scene": old_scene,
        "new_scene": new_scene,
        "region_changed": old_scene.get("region_type") != new_scene.get("region_type"),
    }


async def _build_scene_context(
    location_id: str,
    session: SessionData,
    location: dict | None = None,
    *,
    instant: datetime | None = None,
    crossed: Way | None = None,
    content=db_content_queries,
    queries=db_queries,
    relationship_queries=db_relationship_queries,
) -> dict:
    if location is None:
        location = await content.get_location(location_id)
    if location is None:
        raise ToolError(f"Location '{location_id}' not found.")

    if instant is None:
        instant = aethos_clock.now()
    presentation = location_for_period(location, aethos_clock.period(instant))
    speaker_id = session.acting_player_id

    presence, targets_raw, player, market = await asyncio.gather(
        queries.get_npc_presence(location_id, instant=instant),
        queries.get_targets_at_location(location_id),
        queries.get_player(speaker_id),
        queries.get_settlement_market(location, instant),
    )

    offers = {}
    if location_id == session.location_id:
        offers = await quest_offers(
            session.primary_player_id,
            session.present_member_ids,
            (npc["id"] for npc in presence.present),
            queries=queries,
        )
    npcs_raw = presence.present
    if player and speaker_id == session.primary_player_id and player.get("location_id") == location_id:
        npcs_raw = project_refused_companion(npcs_raw, player, location_id)
    dispositions = await resolve_dispositions(
        npcs_raw, speaker_id, instant, relationship_queries_mod=relationship_queries
    )
    npcs = []
    for npc in npcs_raw:
        summary = _npc_summary(npc, dispositions[npc["id"]])
        if npc["id"] in offers:
            summary["quest_offers"] = offers[npc["id"]]
        npcs.append(summary)

    targets = [_target_summary(t) for t in targets_raw]
    player_info = _player_summary(player) if player else None

    result = {
        **await encounter_registry.location_facts(
            session, queries=queries, content=content, location_id=location_id, location=location
        ),
        "scene_encounters": await scene_encounter_registry.scene_facts(
            session, location_id, queries=queries, content=content
        ),
        "location": {**_location_for_narration(presentation), **location_weather(location, instant)},
        **market_field(market),
        "npcs": npcs,
        "away_npcs": await describe_absences(presence, instant, content=content),
        "companion_reinvitation": reinvitation_facts(npcs_raw, speaker_id),
        "targets": targets,
        "player": player_info,
    }

    if None in offers:
        result["quest_offers"] = offers[None]
    if location_id == session.location_id:
        result.update(
            await describe_gates(
                location, result["location"], session.present_member_ids, content=content, crossed=crossed
            )
        )
    return result


@function_tool()
@db_tool
async def enter_location(context: RunContext[SessionData], location_id: str) -> str:
    """Get everything about a location in one call: scene details, NPCs present,
    absent NPCs with their current places and return times, combat targets, and player status. Call this when entering a new area or
    starting a session. Use the returned IDs for follow-up tools like
    query_info(kind="npc") (for deeper NPC interaction); the returned targets list
    surfaces any hostiles present for combat."""
    return await _enter_location_impl(context, location_id)


async def _enter_location_impl(
    context: RunContext[SessionData],
    location_id: str,
    *,
    content=db_content_queries,
    queries=db_queries,
    relationship_queries=db_relationship_queries,
) -> str:
    logger.info("enter_location called: location_id=%s", location_id)
    _validate_id(location_id, "location_id")
    session: SessionData = context.userdata

    result = await _build_scene_context(
        location_id, session, content=content, queries=queries, relationship_queries=relationship_queries
    )
    logger.info(
        "enter_location result: %d NPCs, %d targets at %s",
        len(result.get("npcs", [])),
        len(result.get("targets", [])),
        location_id,
    )
    return json.dumps(result)
