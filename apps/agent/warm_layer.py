"""Load and assemble the dynamic prompt for the session's current scene."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

import aethos_clock
import db_activity_queries
import db_content_queries
import db_queries
import db_quest_queries
import db_training
import scene_state
import warm_prompts
from alignment_heartbeat import TRANSIENT_IO_ERRORS
from disposition import resolve_dispositions
from exit_policy import GateFacts
from guidance_ladder import current_stage
from location_gates import evaluate_ways
from npc_presence import (
    NPCPresence,
    project_refused_companion,
    quest_npc_locations,
    warm_npc_presence,
)
from quest_admission import quest_offers
from region_types import REGION_CITY
from sanitize import sanitize_for_prompt
from speaker_context import build_speaker_context

if TYPE_CHECKING:
    from hollowed_hallucinations import HallucinationSelections
    from session_data import SessionData

logger = logging.getLogger("divineruin.background")


@dataclass(frozen=True)
class WarmLayer:
    text: str
    quests: list[dict]
    scene_cache: dict[str, dict]
    open_scene_ids: tuple[str, ...]
    primary_player: dict | None
    npc_locations: dict[str, str | None]


async def gather_warm_layer(
    sd: SessionData, primary: str, agent: object, hallucination_selections: HallucinationSelections
) -> WarmLayer | None:
    craft_members, instant = sd.present_member_ids, aethos_clock.now()
    try:
        (
            quests,
            location,
            (presence, away),
            training,
            open_scene_ids,
            (decisions, resolved),
        ) = await asyncio.gather(
            db_quest_queries.get_active_player_quests(primary),
            db_content_queries.get_location(sd.location_id),
            warm_npc_presence(sd, agent, instant, queries=db_queries),
            db_training.get_player_active_training_activities(sd.primary_player_id),
            scene_state.open_scene_ids(primary),
            asyncio.gather(
                db_quest_queries.get_player_quest_decisions(sd.primary_player_id),
                asyncio.gather(
                    *(db_activity_queries.get_player_activities(pid, status="resolved") for pid in craft_members)
                ),
            ),
        )
        scene_cache = await _load_warm_scenes(quests, open_scene_ids)
    except TRANSIENT_IO_ERRORS:
        logger.error("Warm layer data fetch failed", exc_info=True)
        return None

    players, training_by_player = await _refresh_speakers(sd, quests, training)
    primary_player = players.get(primary)

    try:
        # Update hot context caches on SessionData (read by voice loop, zero I/O)
        sd.cached_location_name = (location or {}).get("name", sd.location_id)
        npcs_raw = _warm_present_npcs(presence, primary_player, sd)
        known_npcs = {npc_id: fact.current_room for npc_id, fact in presence.facts.items()}
        npc_locations = await quest_npc_locations(map(current_stage, quests), instant, known_npcs)
        present = sd.present_member_ids
        hallucinations = await hallucination_selections.for_present_players(players, present, sd.location_id)
        scheduled_facts = presence.scheduled or {}
        scheduled = {
            npc["id"]: npc["name"]
            for npc in presence.candidates
            if scheduled_facts[npc["id"]].current_room == sd.location_id
        }
        offers = await quest_offers(primary, present, scheduled, queries=db_queries)
        location_id, player_id = sd.location_id, sd.primary_player_id
        companion, corruption_level = sd.companion, sd.corruption_level
        market = await db_queries.get_settlement_market(location, instant)
        decision_quests = [
            (quest_id, choices, await db_content_queries.get_quest(quest_id)) for quest_id, choices in decisions.items()
        ]
        ways, gate_facts = await evaluate_ways(location_id, location, present) if location else ({}, GateFacts())
        addressable_npcs = []
        if location and npcs_raw and location.get("region_type", REGION_CITY) == REGION_CITY:
            dispositions = await resolve_dispositions(npcs_raw, player_id, instant)
            addressable_npcs = [(npc, dispositions[npc["id"]]) for npc in npcs_raw]
        base = warm_prompts.build_warm_layer(
            location_id,
            player_id,
            companion=companion,
            quests=quests,
            corruption_level=corruption_level,
            location=location,
            market=market,
            ways=ways,
            gate_facts=gate_facts,
            addressable_npcs=addressable_npcs,
            npcs_raw=npcs_raw,
            offered_quests=[
                (scheduled[giver] if giver is not None else None, quest)
                for giver, giver_offers in offers.items()
                for quest in giver_offers
            ],
            away_npcs=away,
            npc_locations=npc_locations,
            scene_cache=scene_cache,
            training_by_player=training_by_player,
            open_scene_ids=open_scene_ids,
            party_member_ids=present,
            decision_quests=decision_quests,
            hallucinations=hallucinations,
            resolved_activities_by_player=dict(zip(craft_members, resolved, strict=True)),
            players=players,
            instant=instant,
        )
    except TRANSIENT_IO_ERRORS:
        logger.error("Warm layer build failed", exc_info=True)
        return None
    return WarmLayer(base, quests, scene_cache, open_scene_ids, primary_player, npc_locations)


async def _load_warm_scenes(quests: list[dict], open_scene_ids: tuple[str, ...]) -> dict[str, dict]:
    scene_ids = dict.fromkeys(open_scene_ids)
    for quest in quests:
        for entry in quest.get("scene_graph", []):
            if scene_id := entry.get("scene_id"):
                scene_ids.setdefault(scene_id)
    return await db_content_queries.get_scenes_batch(list(scene_ids)) if scene_ids else {}


def _warm_present_npcs(presence: NPCPresence, player: dict | None, session: SessionData) -> list[dict]:
    session.cached_npc_names = [
        sanitize_for_prompt(n.get("name", n.get("id", "?")), max_len=100) for n in presence.present
    ]
    # Keep private reinvitation facts out of the shared speaker names.
    if player is not None and not session.in_combat:
        return project_refused_companion(presence.present, player, session.location_id)
    return presence.present


async def _refresh_speakers(
    sd: SessionData, host_quests: list[dict], host_training: list[dict]
) -> tuple[dict[str, dict], dict[str, list[dict]]]:
    member_ids = sd.party.member_ids
    current = sd.speaker_summaries
    refreshed = {pid: current[pid] for pid in member_ids if pid in current}
    players = {}
    training_by_player = {sd.primary_player_id: host_training}
    for pid in member_ids:
        try:
            player, activities = await asyncio.gather(
                db_queries.get_player(pid),
                db_activity_queries.get_player_activities(pid, status="in_progress"),
            )
            if player is None:
                logger.warning("Speaker player %s is missing", pid)
                continue
            players[pid] = player
            if pid == sd.primary_player_id:
                quests, training = host_quests, host_training
            else:
                quests, training = await asyncio.gather(
                    db_quest_queries.get_active_player_quests(pid),
                    db_training.get_player_active_training_activities(pid),
                )
        except TRANSIENT_IO_ERRORS:
            logger.warning("Speaker refresh failed for %s", pid, exc_info=True)
            continue
        training_by_player[pid] = training
        refreshed[pid] = build_speaker_context(pid, player, quests, activities, training)
    sd.speaker_summaries = refreshed
    return players, training_by_player
