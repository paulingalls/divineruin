"""Record an authenticated request to meet or re-invite a refused companion."""

import json
import time

from livekit.agents.llm import ToolError

import db
import db_mutations
import db_queries
from attribute_increase_events import publish_snapshots
from companion_profiles import get_companion_profile
from companion_refusal import (
    PLAYER_INITIATED_FLAG,
    REFUSAL_FLAG,
    can_seek_companion,
    get_companion_refusal,
    refused_companion_present,
)
from companion_relationship_queries import hydrate_assigned_companion_state
from session_data import SessionData


async def select(session: SessionData, actor: str, companion_id: str, option: str) -> str:
    if actor != session.primary_player_id:
        raise ToolError("Only the primary player can seek or re-invite their companion.")
    if option not in ("seek", "invite"):
        raise ToolError("Use the offered seek or invite option.")
    async with session.combat_state_lock:
        if session.in_combat:
            raise ToolError("Wait until combat ends to seek or invite your companion.")

        async with db.transaction() as conn:
            player = await db_queries.get_player(actor, conn=conn, for_update=True)
            if player is None:
                raise RuntimeError(f"Missing player {actor!r} during companion re-invitation")
            refusal = get_companion_refusal(player)
            if refusal is None:
                raise ToolError("You have no saved refusal to resolve.")
            if refusal["companion_id"] != companion_id:
                raise ToolError("This is not your saved companion.")
            location = player["location_id"]
            name = get_companion_profile(companion_id).name
            session.validate_acting_player(actor)
            companion = None
            if option == "seek":
                present = await db_queries.get_npcs_at_location(location, conn=conn)
                if not any(can_seek_companion(refusal, npc) for npc in present):
                    raise ToolError("You can only seek a hard-refused companion when someone with the lead is here.")
                await db_mutations.set_player_flag(
                    actor, REFUSAL_FLAG, {**refusal, "asked_at_guild_hall": True}, conn=conn
                )
            else:
                if not refused_companion_present(refusal, location):
                    raise ToolError(f"{name} is not present here.")
                flags = dict(player["flags"])
                del flags[REFUSAL_FLAG]
                if refusal["kind"] == "hard":
                    flags[PLAYER_INITIATED_FLAG] = companion_id
                await conn.execute(
                    "UPDATE players SET data = jsonb_set(data, '{flags}', $2::jsonb) WHERE player_id = $1",
                    actor,
                    json.dumps(flags),
                )
                updated = await db_queries.get_player(actor, conn=conn)
                assert updated is not None
                companion = await hydrate_assigned_companion_state(actor, updated, conn=conn)
                if companion is None or companion.id != companion_id:
                    raise RuntimeError("The cleared refusal did not restore the saved companion assignment")

        if companion is not None:
            companion.last_speech_time = time.time()
            session.companion = companion
        if session.background is not None:
            await session.background.refresh_companion_context()
        if companion is not None:
            await publish_snapshots(session, [actor])

    narration = (
        f"{name} will meet you at the guild hall. They have not joined the party."
        if companion is None
        else f"{name} joined your party."
    )
    if companion is not None and companion.player_initiated:
        narration += " You initiated this relationship."
    return json.dumps(
        {
            "player_id": actor,
            "companion_id": companion_id,
            "name": name,
            "location_id": location,
            "joined": companion is not None,
            "refusal_cleared": companion is not None,
            "player_initiated": companion is not None and companion.player_initiated,
            "narration": narration,
        }
    )
