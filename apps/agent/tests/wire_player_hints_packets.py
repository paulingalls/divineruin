"""Deliver captured mobile bytes through the agent's LiveKit callbacks."""

import asyncio
import faulthandler
import json
import logging
import sys
from typing import Any
from unittest.mock import create_autospec, patch

faulthandler.dump_traceback_later(float(sys.argv[1]))

from _paid_tests import install_paid_call_guard  # noqa: E402

install_paid_call_guard()

from aethos_clock_fixture import fixed_clock  # noqa: E402
from catalog_fixtures import install_session_catalogs, install_test_catalogs  # noqa: E402
from livekit import rtc  # noqa: E402
from livekit.agents import AgentSession  # noqa: E402
from livekit.rtc._proto.participant_pb2 import OwnedParticipant, ParticipantInfo  # noqa: E402
from livekit.rtc._proto.room_pb2 import KIND_RELIABLE  # noqa: E402
from sample_fixtures import make_context  # noqa: E402

from card_tap_handler import CardTapHandler, start_specialization_tap  # noqa: E402
from leave_request_handler import LeaveRequestHandler  # noqa: E402
from participant_lifecycle import PartyLifecycle  # noqa: E402
from racial_resonance import get_race  # noqa: E402
from session_data import CreationState, SessionData  # noqa: E402
from session_startup import GameplayInputOwner  # noqa: E402


class Warnings(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


async def deliver(case: dict[str, Any], warnings: Warnings) -> dict[str, Any]:
    room = rtc.Room()
    session = create_autospec(AgentSession, instance=True)
    sender = case["sender"]
    participant = rtc.RemoteParticipant(OwnedParticipant(info=ParticipantInfo(identity=sender)))
    sd = SessionData(player_id=sender, location_id="", room=room)
    route = case["route"]
    replies: list[dict[str, Any]] = []

    def reply(**kwargs: Any) -> None:
        replies.append({**kwargs, "actor": sd.acting_player_id})

    session.generate_reply.side_effect = reply
    if route == "creation":
        sd.creation_state = CreationState()
        handler = CardTapHandler(room, session, sd)
        handler.start()
    elif route == "specialization":
        sd = make_context(player_id="wire-host", room=room, party_member_ids=[sender]).userdata
        with patch("participant_lifecycle.PartyLifecycle._publish_member_snapshot", autospec=True):
            lifecycle = PartyLifecycle(room, sd, queries=None, resonance_mod=None, concentration_mod=None)
            sd.multiplayer_owner = create_autospec(GameplayInputOwner, instance=True)
            sd.multiplayer_owner.lifecycle = lifecycle
            room.emit("participant_connected", participant)
            assert await lifecycle.authorize(sender) is not None
        handler = start_specialization_tap(room, session, sd)
    elif route == "leave":
        handler = LeaveRequestHandler(room, session, sd)
        handler.start()
    else:
        raise ValueError(route)

    def emit(capture: dict[str, Any]) -> None:
        packet = rtc.DataPacket(bytes(capture["bytes"]), KIND_RELIABLE, participant, capture["topic"])
        room.emit("data_received", packet)

    with (
        patch("room_admin.remove_player", autospec=True) as remove,
        patch("session_outcome.complete", autospec=True) as complete,
    ):
        warnings.messages.clear()
        emit(case["invalid"])
        await asyncio.sleep(0)
        rejection = {
            "warnings": warnings.messages.copy(),
            "replies": replies.copy(),
            "leaveStarted": any((sd.session_end_task, sd.departure_task, sd.departing_player_id)),
            "leaveIO": bool(remove.called or complete.called or session.aclose.called),
        }

        emit(case["valid"])
        if route == "leave" and sd.session_end_task is not None:
            await sd.session_end_task
            remove.assert_awaited_once_with(room.name, sender)
            complete.assert_awaited_once_with(sender, sd.session_id, "failed")
            session.aclose.assert_awaited_once_with()
        acted = {"replies": replies.copy(), "closed": bool(session.aclose.await_count)}
        if route == "creation":
            acted["description"] = get_race("elari").description

        handler.stop()
        warnings.messages.clear()
        replies.clear()
        # A schema refusal reaches admission even during cooldown or after leave.
        emit(case["invalid"])
        await asyncio.sleep(0)
        if route == "specialization":
            await lifecycle.aclose()
        return {"rejection": rejection, "acted": acted, "afterStop": warnings.messages.copy()}


async def main() -> None:
    install_test_catalogs()
    warnings = Warnings()
    logging.getLogger().addHandler(warnings)
    faulthandler.dump_traceback_later(float(sys.argv[2]))
    print("READY", flush=True)
    print(json.dumps([await deliver(case, warnings) for case in json.load(sys.stdin)]))


if __name__ == "__main__":
    try:
        install_session_catalogs()
        with fixed_clock():
            asyncio.run(main())
    finally:
        faulthandler.cancel_dump_traceback_later()
