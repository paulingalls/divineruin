"""Read the NPCs whose schedules place them on the current stage."""

import json

import asyncpg

import aethos_clock
import traveling_merchant
from companion_profiles import get_companion_profile
from companion_prompts import companion_voice_direction
from companion_refusal import can_seek_companion, get_companion_refusal, refused_companion_present, reinvitation_action
from content_retirement import is_retired

HARD_REFUSAL_LEAD = "companion_hard_refusal"


async def npcs_at_location(location_id: str, conn: asyncpg.Connection | asyncpg.Pool) -> list[dict]:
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
    instant = aethos_clock.now()
    present = []
    for row in rows:
        npc_id = row["id"]
        npc = json.loads(row["data"])
        if is_retired(npc):
            continue
        itinerary = traveling_merchant.parse_itinerary(npc_id, npc)
        if itinerary is not None:
            slot = traveling_merchant.opening(npc_id, itinerary, instant)
            if not traveling_merchant.is_present(itinerary, slot, location_id, instant):
                continue
        present.append({"id": npc_id, **npc})
    return present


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
    if can_seek_companion(refusal, location_id):
        return [
            {
                **npc,
                "reinvitation": {
                    "lead": npc["knowledge"][HARD_REFUSAL_LEAD][0],
                    "action": reinvitation_action(companion_id, "seek"),
                },
            }
            if HARD_REFUSAL_LEAD in npc.get("knowledge", {})
            else npc
            for npc in npcs
        ]
    return npcs


def reinvitation_facts(npcs: list[dict], player_id: str) -> dict | None:
    for npc in npcs:
        if facts := npc.get("reinvitation"):
            return {"player_id": player_id, "npc_id": npc["id"], "name": npc["name"], **facts}
    return None
