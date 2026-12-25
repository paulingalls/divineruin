"""Run the authored beats of a guided scene."""

import logging
import time
from typing import Any

from livekit.agents import llm

import db_session_queries
import event_types as E
from base_agent import BaseGameAgent
from check_tools import check
from game_events import publish_game_event
from guided_scene_prompt import build_guided_scene_instructions
from guided_scene_tools import advance_guided_beat
from query_tools import query_info
from scene_tools import enter_location
from session_data import SessionData
from session_tools import record_story_moment

logger = logging.getLogger("divineruin.guided_scene")

GUIDED_SCENE_TOOLS = [
    enter_location,
    query_info,
    check,
    record_story_moment,
    advance_guided_beat,
]


class GuidedSceneAgent(BaseGameAgent):
    def __init__(
        self,
        scene: dict,
        beat_id: str,
        chat_ctx: Any = None,
        companion_id: str | None = None,
        *,
        returning: bool = False,
        companion_joined: bool | None = None,
    ) -> None:
        super().__init__(
            instructions=build_guided_scene_instructions(
                scene, beat_id, companion_id, companion_joined=companion_joined
            ),
            tools=GUIDED_SCENE_TOOLS,
            chat_ctx=chat_ctx,
        )
        self.scene = scene
        self.beat_id = beat_id
        self._returning = returning

    async def _enter(self) -> None:
        await super()._enter()
        sd: SessionData = self.session.userdata
        if self._returning:
            try:
                payload = await db_session_queries.get_session_init_payload(
                    sd.player_id, present_member_ids=sd.present_member_ids
                )
                await publish_game_event(
                    sd.room, E.SESSION_INIT, payload, sd.event_bus, destination_identities=[sd.player_id]
                )
            except Exception:
                logger.exception("Failed to publish session_init after guided scene reconnect")

        if self.beat_id == self.scene["guided"]["beats"][0]["id"]:
            self.session.generate_reply(
                instructions=(
                    f"Call enter_location with {sd.location_id!r} to get scene context. "
                    + self.scene["guided"]["first_reply"]
                ),
            )

    async def on_user_turn_completed(self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage) -> None:
        sd: SessionData = self.session.userdata
        sd.last_player_speech_time = time.time()
