"""Read the NPCs whose schedules place them on the current stage."""

import json
from datetime import datetime
from typing import NamedTuple

import asyncpg

import aethos_clock
import traveling_merchant
from companion_profiles import get_companion_profile
from companion_prompts import companion_voice_direction
from companion_refusal import (
    HARD_REFUSAL_LEAD,
    can_seek_companion,
    get_companion_refusal,
    refused_companion_present,
    reinvitation_action,
)
from npc_schedule import location_for_schedule


class NPCPresence(NamedTuple):
    candidates: list[dict]
    present: list[dict]


async def npcs_at_location(
    location_id: str, conn: asyncpg.Connection | asyncpg.Pool, *, instant: datetime | None = None
) -> list[dict]:
    return (await read_npc_presence(location_id, conn, instant=instant)).present


async def read_npc_presence(
    location_id: str, conn: asyncpg.Connection | asyncpg.Pool, *, instant: datetime | None = None
) -> NPCPresence:
    if instant is None:
        instant = aethos_clock.now()
    rows = await conn.fetch(
        """
        SELECT id, data FROM npcs
        WHERE EXISTS (
            SELECT 1 FROM jsonb_each_text(data->'schedule') AS s(k, v)
            WHERE v = $1
        )
        """,
        location_id,
    )
    candidates = [{**json.loads(row["data"]), "id": row["id"]} for row in rows]
    present = []
    for npc in candidates:
        npc_id = npc["id"]
        itinerary = traveling_merchant.parse_itinerary(npc_id, npc)
        if location_for_schedule(npc["schedule"], instant) != location_id:
            continue
        if itinerary is not None:
            slot = traveling_merchant.opening(npc_id, itinerary, instant)
            if not traveling_merchant.is_present(itinerary, slot, location_id, instant):
                continue
        present.append(npc)
    return NPCPresence(candidates, present)


def project_refused_companion(npcs: list[dict], player: dict, location_id: str) -> list[dict]:
    refusal = get_companion_refusal(player)
    if refusal is None:
        return npcs

    companion_id = refusal["companion_id"]
    if refused_companion_present(refusal, location_id):
        profile = get_companion_profile(companion_id)
        return [
            *npcs,
            {
                "id": profile.id,
                "name": profile.name,
                "role": "independent traveler",
                "appearance": profile.appearance,
                "personality": profile.personality,
                "speech_style": profile.speech_style,
                "mannerisms": profile.mannerisms,
                "default_disposition": profile.default_disposition,
                "voice_id": profile.voice_id,
                "non_verbal": profile.non_verbal,
                "voice_notes": companion_voice_direction(profile),
                "reinvitation": {"action": reinvitation_action(companion_id, "invite")},
            },
        ]
    return [
        {
            **npc,
            "reinvitation": {
                "lead": npc["knowledge"][HARD_REFUSAL_LEAD][0],
                "action": reinvitation_action(companion_id, "seek"),
            },
        }
        if can_seek_companion(refusal, npc)
        else npc
        for npc in npcs
    ]


def reinvitation_facts(npcs: list[dict], player_id: str) -> dict | None:
    for npc in npcs:
        if facts := npc.get("reinvitation"):
            return {"player_id": player_id, "npc_id": npc["id"], "name": npc["name"], **facts}
    return None
