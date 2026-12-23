"""Resolve scheduled NPC presence and DM-facing whereabouts."""

import asyncio
import json
from collections.abc import Iterable
from datetime import datetime
from typing import TYPE_CHECKING, NamedTuple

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
from content_retirement import is_retired
from npc_schedule import schedule_whereabouts

if TYPE_CHECKING:
    from session_data import SessionData


class Whereabouts(NamedTuple):
    current_room: str | None
    returns: datetime | None


class PresenceHold(NamedTuple):
    agent: object
    room: str
    witness: str | None

    def keeps_npc(self, npc_id: str, *, traveling: bool) -> bool:
        from merchant_tools import in_entry_trade_roster

        return self.witness == npc_id or (not traveling and in_entry_trade_roster(self.agent, self.room, npc_id))


async def session_hold(session: "SessionData", agent: object) -> PresenceHold:
    import db_queries
    from encounter_testimony import entry_witness

    state = session.combat_state
    if state is not None and (witness := await entry_witness(state, queries=db_queries)) is not None:
        return PresenceHold(agent, state.location_id, witness)
    return PresenceHold(agent, session.location_id, None)


def npc_whereabouts(
    npc_id: str, npc: dict, requested_room: str | None, instant: datetime, hold: PresenceHold | None = None
) -> Whereabouts:
    return npc_presence_facts(npc_id, npc, requested_room, instant, hold)[1]


def npc_presence_facts(
    npc_id: str, npc: dict, requested_room: str | None, instant: datetime, hold: PresenceHold | None
) -> tuple[Whereabouts, Whereabouts]:
    itinerary = traveling_merchant.parse_itinerary(npc_id, npc)
    scheduled = _scheduled_whereabouts(npc_id, npc, requested_room, instant, itinerary)
    if hold is not None and hold.keeps_npc(npc_id, traveling=itinerary is not None):
        return scheduled, Whereabouts(hold.room, None)
    return scheduled, scheduled


def _scheduled_whereabouts(
    npc_id: str,
    npc: dict,
    requested_room: str | None,
    instant: datetime,
    itinerary: traveling_merchant.Itinerary | None,
) -> Whereabouts:
    if is_retired(npc):
        return Whereabouts(None, None)
    if itinerary is not None:
        slot = traveling_merchant.opening(npc_id, itinerary, instant)
        if traveling_merchant.is_present(itinerary, slot, itinerary.location_id, instant):
            return Whereabouts(itinerary.location_id, None)
        return Whereabouts(None, slot.opens_at if requested_room == itinerary.location_id else None)

    current, returns = schedule_whereabouts(npc["schedule"], instant, requested_room)
    return Whereabouts(current, returns)


async def describe_whereabouts(
    rows: list[tuple[str, dict, Whereabouts]],
    instant: datetime,
    *,
    content=None,
) -> list[dict]:
    import db_content_queries

    content = db_content_queries if content is None else content
    room_ids = dict.fromkeys(room for _, _, fact in rows if (room := fact.current_room) is not None)
    locations = await asyncio.gather(*(content.get_location(room_id) for room_id in room_ids))
    rooms = {}
    for room_id, location in zip(room_ids, locations, strict=True):
        if location is None:
            raise ValueError(f"NPC whereabouts references missing location {room_id!r}")
        rooms[room_id] = {"id": room_id, "name": location["name"]}

    results = []
    for npc_id, npc, fact in rows:
        result = {
            "id": npc_id,
            "name": npc["name"],
            "current_location": rooms[fact.current_room] if fact.current_room is not None else None,
        }
        if fact.returns is not None:
            result["returns_at"] = aethos_clock.spoken_time(fact.returns, instant)
        results.append(result)
    return results


def whereabouts_text(fact: dict) -> str:
    from sanitize import sanitize_for_prompt

    room = fact["current_location"]
    place = f"in {room['name']} ({room['id']})" if room is not None else "away with no known location"
    if "returns_at" in fact:
        place += f", back {fact['returns_at']}"
    return " ".join(sanitize_for_prompt(place, max_len=260).split())


async def quest_npc_locations(
    stages: Iterable[dict | None],
    instant: datetime,
    known: dict[str, str | None] | None = None,
) -> dict[str, str | None]:
    import db_content_queries
    from guidance_ladder import stage_npc

    ids = dict.fromkeys(npc_id for stage in stages if stage is not None and (npc_id := stage_npc(stage)) is not None)
    known = known or {}
    missing = [npc_id for npc_id in ids if npc_id not in known]
    rows = await asyncio.gather(*(db_content_queries.get_npc(npc_id) for npc_id in missing))
    result = {npc_id: known[npc_id] for npc_id in ids if npc_id in known}
    for npc_id, row in zip(missing, rows, strict=True):
        if row is None:
            raise ValueError(f"Quest target references missing NPC {npc_id!r}")
        result[npc_id] = npc_whereabouts(npc_id, row, None, instant).current_room
    return result


class NPCPresence(NamedTuple):
    candidates: list[dict]
    present: list[dict]
    facts: dict[str, Whereabouts]


async def npcs_at_location(
    location_id: str, conn: asyncpg.Connection | asyncpg.Pool, *, instant: datetime | None = None
) -> list[dict]:
    return (await read_npc_presence(location_id, conn, instant=instant)).present


async def read_npc_presence(
    location_id: str,
    conn: asyncpg.Connection | asyncpg.Pool,
    *,
    instant: datetime | None = None,
    hold: PresenceHold | None = None,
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
    facts = {npc["id"]: npc_whereabouts(npc["id"], npc, location_id, instant, hold) for npc in candidates}
    present = [npc for npc in candidates if facts[npc["id"]].current_room == location_id]
    return NPCPresence(candidates, present, facts)


async def describe_absences(presence: NPCPresence, instant: datetime, *, content=None) -> list[dict]:
    return await describe_whereabouts(
        [
            (npc["id"], npc, presence.facts[npc["id"]])
            for npc in sorted(presence.candidates, key=lambda row: row["id"])
            if presence.facts[npc["id"]].returns is not None
        ],
        instant,
        content=content,
    )


async def warm_npc_presence(
    session: "SessionData", agent: object, instant: datetime, *, queries
) -> tuple[NPCPresence, list[dict]]:
    hold = await session_hold(session, agent)
    presence = await queries.get_npc_presence(session.location_id, instant=instant, hold=hold)
    return presence, await describe_absences(presence, instant)


def warm_present_npcs(presence: NPCPresence, player: dict | None, session: "SessionData") -> list[dict]:
    from sanitize import sanitize_for_prompt

    session.cached_npc_names = [
        sanitize_for_prompt(n.get("name", n.get("id", "?")), max_len=100) for n in presence.present
    ]
    # Keep private reinvitation facts out of the shared speaker names.
    if player is not None and not session.in_combat:
        return project_refused_companion(presence.present, player, session.location_id)
    return presence.present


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
