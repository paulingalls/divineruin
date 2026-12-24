"""Onboarding tools — beat advancement for the OnboardingAgent."""

import json
import logging
import time
from typing import Literal

from livekit.agents import Agent
from livekit.agents.llm import ChatContext, ToolError, function_tool
from livekit.agents.voice import RunContext

import db
import db_mutations
import db_queries
from action_sound_content import ACTION_SOUND_EXPORTS, publish_action_sound
from companion_profiles import get_companion_profile
from companion_refusal import REFUSAL_FLAG, CompanionRefusal, RefusalKind, stored_companion_id
from companion_relationship_queries import hydrate_assigned_companion_state
from player_flag_effect import COMPANION_MET
from session_data import SessionData

logger = logging.getLogger("divineruin.onboarding_tools")

ONBOARDING_COMPLETE = "complete"

BEAT_NAMES = {
    1: "arrival",
    2: "market",
    3: "companion_meeting",
}
FINAL_BEAT = max(BEAT_NAMES)


# Keep the nullable choice split so LiveKit does not compile null into the enum.
@function_tool
async def advance_onboarding_beat(
    context: RunContext,
    companion_choice: Literal["accept"] | RefusalKind | None = None,
) -> str | tuple[Agent, str]:
    """Advance to the next onboarding beat.

    Call when the current beat's completion conditions are met.
    Beat 1 (Arrival): After initial narration delivered.
    Beat 2 (Market): After 2-3 player exchanges.
    Beat 3 (Companion Meeting): Record the player's explicit answer: accept, soft ("not right now"),
    or hard ("leave me alone"). Each answer completes onboarding and starts exploration.
    Use null for companion_choice on earlier beats.
    """
    sd: SessionData = context.userdata

    if sd.onboarding_beat is None:
        raise ToolError("Not in onboarding mode.")

    current = sd.onboarding_beat

    if current == FINAL_BEAT:
        if companion_choice is None:
            raise ToolError("Ask whether to travel together, then choose accept, soft, or hard.")
        return await _complete_meeting(sd, companion_choice)
    if companion_choice in ("soft", "hard"):
        raise ToolError("Record a companion refusal at the companion meeting on beat 3.")

    next_beat = current + 1
    sd.onboarding_beat = next_beat
    await db_mutations.set_player_flag(sd.player_id, "onboarding_beat", next_beat)
    sound_id = ACTION_SOUND_EXPORTS["ACTION_ADVANCE_ONBOARDING_BEAT"]
    await publish_action_sound(sd, sound_id)

    beat_name = BEAT_NAMES.get(next_beat, "unknown")
    logger.info("Player %s advanced to onboarding beat %d (%s)", sd.player_id, next_beat, beat_name)

    return json.dumps({"beat": next_beat, "beat_name": beat_name})


async def _complete_meeting(sd: SessionData, choice: Literal["accept"] | RefusalKind) -> tuple[Agent, str]:
    from gameplay_agent import create_gameplay_agent
    from region_types import REGION_CITY

    result: dict = {"onboarding_complete": True, "location": sd.location_id}
    async with db.transaction() as conn:
        player = await db_queries.get_player(sd.player_id, conn=conn, for_update=True)
        if player is None:
            raise ToolError(f"Player {sd.player_id!r} missing during companion assignment")
        if player.get("flags", {}).get("onboarding_beat") != FINAL_BEAT:
            raise ToolError("The companion meeting is no longer at beat 3. Reload the session to continue.")
        if choice == "accept":
            companion = await hydrate_assigned_companion_state(sd.player_id, player, conn=conn)
            if companion is None:
                raise RuntimeError("Cannot accept at an onboarding meeting with a saved refusal")
            meeting = f"They met companion {companion.name}, and remain at {sd.location_id}."
        else:
            companion = None
            companion_id = stored_companion_id(player)
            name = get_companion_profile(companion_id).name
            refusal: CompanionRefusal = {"kind": choice, "companion_id": companion_id}
            await db_mutations.set_player_flag(sd.player_id, REFUSAL_FLAG, dict(refusal), conn=conn)
            departure = f"The player gave {name} a {choice} refusal. {name} did not join. Narrate their departure."
            result.update(companion_refusal=refusal, narration=departure)
            meeting = f"{departure} The player is alone at {sd.location_id}."
        await db_mutations.set_player_flag(sd.player_id, COMPANION_MET, True, conn=conn)
        await db_mutations.set_player_flag(sd.player_id, "onboarding_beat", ONBOARDING_COMPLETE, conn=conn)

    if companion is not None:
        companion.last_speech_time = time.time()
    sd.companion = companion
    sd.onboarding_beat = None

    summary_ctx = ChatContext()
    summary_ctx.add_message(
        role="system",
        content=f"Player completed onboarding. {meeting} Begin open-world gameplay.",
    )
    agent = create_gameplay_agent(REGION_CITY, sd.location_id, companion=companion, chat_ctx=summary_ctx)
    await publish_action_sound(sd, ACTION_SOUND_EXPORTS["ACTION_ADVANCE_ONBOARDING_BEAT"])
    return agent, json.dumps(result)
