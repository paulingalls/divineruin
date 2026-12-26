"""Session-scoped explicit Leave over LiveKit's authenticated data channel."""

import asyncio
import logging
from contextvars import copy_context
from functools import partial

from livekit import rtc
from livekit.agents import AgentSession

import event_types as E
import room_admin
import session_outcome
from card_tap_handler import PLAYER_HINTS_TOPIC, authorized_hint_actor, parse_player_hint
from session_data import SessionData
from session_end import ensure_session_end, run_guest_departure
from task_logging import log_task_failure

logger = logging.getLogger("divineruin.leave_request")


class LeaveRequestHandler:
    def __init__(self, room: rtc.Room, session: AgentSession, userdata: SessionData) -> None:
        self.room, self.session, self.sd = room, session, userdata
        self.close_task: asyncio.Task[None] | None = None
        self._held: dict[str, int | None] = {}

    def start(self) -> None:
        self.sd.leave_owner = self
        self.room.on("data_received", self._received)

    def stop(self, _event: object = None) -> None:
        self.room.off("data_received", self._received)

    def _received(self, packet: rtc.DataPacket) -> None:
        if packet.topic != PLAYER_HINTS_TOPIC:
            return
        admitted = parse_player_hint(packet)
        if admitted is None:
            return
        payload, sender = admitted
        if payload["type"] != E.LEAVE_REQUESTED:
            return
        if authorized_hint_actor(self.sd, sender) is None:
            return
        self._leave(sender)

    def _generation(self, player_id: str) -> int | None:
        owner = self.sd.multiplayer_owner
        return None if owner is None else owner.lifecycle.current_generation(player_id)

    def replay_held(self) -> None:
        held, self._held = self._held, {}
        # A farewell's done callback still carries its speaker's actor binding.
        context = copy_context()
        context.run(self.sd._actor_binding.set, None)
        for sender, generation in held.items():
            # A player who reconnected after asking to leave has come back to play.
            if self.sd.party.contains(sender) and self._generation(sender) in (generation, None):
                context.run(self._leave, sender)

    def _leave(self, sender: str) -> None:
        if self.sd.session_end_task is not None:
            return
        if self.sd.departing_player_id is not None:
            self._held[sender] = self._generation(sender)
            return
        if self.sd.background is None:
            # Creation and guided scenes have no recap to publish; end the room for the player now
            # rather than leave their client "wrapping up" until its fallback.
            if self.close_task is not None:
                return
            self.close_task = asyncio.create_task(self._end_before_gameplay(sender))
            self.sd.session_end_task = self.close_task
            task = self.close_task
        elif len(self.sd.party.members) > 1:
            self.sd.departing_player_id = sender
            self.sd.departure_task = asyncio.create_task(run_guest_departure(self.sd, sender, self.session))
            task = self.sd.departure_task
        else:
            end = ensure_session_end(self.sd, reason="player_leave")
            self.close_task = asyncio.create_task(self._close_after(end))
            task = self.close_task
        task.add_done_callback(partial(log_task_failure, logger=logger, message="Leave failed"))

    async def _end_before_gameplay(self, sender: str) -> None:
        try:
            await room_admin.remove_player(self.room.name, sender)
        finally:
            try:
                await session_outcome.finalize(
                    self.sd.primary_player_id, self.sd.session_id, "failed", self.sd.lifetime, reason="player_leave"
                )
            finally:
                await self.session.aclose()

    async def _close_after(self, end: asyncio.Task[None]) -> None:
        try:
            await asyncio.shield(end)
        finally:
            await self.session.aclose()
