"""Advance the primary player's guided scene and settle companion choices."""

import json
import time
from typing import Literal

from asyncpg import Connection
from livekit.agents import Agent
from livekit.agents.llm import ChatContext, ToolError, function_tool
from livekit.agents.voice import RunContext

import db
import db_content_queries
import db_mutations
import db_queries
import scene_state
from action_sound_content import ACTION_SOUND_EXPORTS, publish_action_sound
from companion_profiles import get_companion_profile
from companion_refusal import REFUSAL_FLAG, CompanionRefusal, RefusalKind, stored_companion_id
from companion_relationship_queries import hydrate_assigned_companion_state
from guided_scene import current_and_next
from player_flag_effect import COMPANION_MET
from session_data import CompanionState, SessionData


async def meet_assigned_companion(player_id: str, player: dict, *, conn: Connection) -> CompanionState:
    companion = await hydrate_assigned_companion_state(player_id, player, conn=conn)
    if companion is None:
        raise RuntimeError("Cannot accept a companion with a saved refusal")
    await db_mutations.set_player_flag(player_id, COMPANION_MET, True, conn=conn)
    companion.last_speech_time = time.time()
    return companion


async def open_exploration(sd: SessionData, chat_ctx: ChatContext) -> Agent:
    from gameplay_agent import create_gameplay_agent

    location = await db_content_queries.get_location(sd.location_id)
    if location is None:
        raise RuntimeError(f"Guided handoff location {sd.location_id!r} is missing")
    sd.corruption_level = location["corruption_level"]
    return create_gameplay_agent(location["region_type"], sd.location_id, companion=sd.companion, chat_ctx=chat_ctx)


# Keep the nullable choice split so LiveKit does not compile null into the enum.
@function_tool
async def advance_guided_beat(
    context: RunContext,
    companion_choice: Literal["accept"] | RefusalKind | None = None,
) -> str | tuple[Agent, str]:
    """Advance when the current guided objective is complete.

    At a companion meeting, record the player's explicit answer: accept, soft
    ("not right now"), or hard ("leave me alone"). Use null at other beats.
    Follow the next objective from the result, or enter exploration when complete.
    """
    from guided_scene_agent import GuidedSceneAgent

    mode = context.session.current_agent
    if not isinstance(mode, GuidedSceneAgent):
        raise ToolError("No active guided scene.")
    sd: SessionData = context.userdata
    player_id = sd.primary_player_id
    expected = mode.beat_id
    current, following = current_and_next(mode.scene, expected)
    meeting = current.get("kind") == "companion_meeting"
    if meeting and companion_choice is None:
        raise ToolError("Ask whether to travel together, then choose accept, soft, or hard.")
    if not meeting and companion_choice is not None:
        raise ToolError("Record a companion choice at the companion meeting.")

    facts: dict = {}
    companion = sd.companion
    scene_id = mode.scene["id"]
    async with db.transaction() as conn:
        player = await db_queries.get_player(player_id, conn=conn, for_update=True)
        if player is None:
            raise ToolError(f"Player {player_id!r} missing during guided scene")
        state = await scene_state.read(player_id, scene_id, conn=conn)
        if state.closed or state.outcome != expected:
            raise ToolError("Guided scene progress has changed. Reload the session to continue.")
        if companion_choice in ("soft", "hard"):
            companion = None
            companion_id = stored_companion_id(player)
            name = get_companion_profile(companion_id).name
            refusal: CompanionRefusal = {"kind": companion_choice, "companion_id": companion_id}
            await db_mutations.set_player_flag(player_id, REFUSAL_FLAG, dict(refusal), conn=conn)
            await db_mutations.set_player_flag(player_id, COMPANION_MET, True, conn=conn)
            facts.update(
                companion_refusal=refusal,
                narration=f"The player gave {name} a {companion_choice} refusal. {name} did not join. "
                "Narrate their departure.",
            )
        elif companion_choice == "accept" or (following is None and not player.get("flags", {}).get(COMPANION_MET)):
            companion = await meet_assigned_companion(player_id, player, conn=conn)
            facts["companion_joined"] = companion.name
        await scene_state.transition(
            player_id,
            scene_id,
            state,
            outcome=following["id"] if following else None,
            close=following is None,
            conn=conn,
        )

    sd.companion = companion
    if following is None:
        company = f"The player travels with {companion.name}." if companion else "The player is alone."
        departure = facts.get("narration", "")
        summary = ChatContext()
        summary.add_message(
            role="system",
            content=f"Player completed the guided scene at {sd.location_id}. {departure} {company} Begin open-world gameplay.",
        )
        agent = await open_exploration(sd, summary)
        output: str | tuple[Agent, str] = (
            agent,
            json.dumps({"guided_scene_complete": True, "location": sd.location_id, **facts}),
        )
    else:
        mode.beat_id = following["id"]
        output = json.dumps({"beat_id": following["id"], "objective": following, **facts})
    await publish_action_sound(sd, ACTION_SOUND_EXPORTS["ACTION_ADVANCE_GUIDED_BEAT"])
    return output
