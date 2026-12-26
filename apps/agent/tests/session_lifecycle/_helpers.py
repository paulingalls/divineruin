"""Shared helpers for the session-lifecycle test suite."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from session_summary_fixture import recap

from session_data import SessionData
from session_end import run_guest_departure


def _make_context(player_id="player_1", location_id="accord_guild_hall", room=None):
    ctx = MagicMock()
    ctx.userdata = SessionData(player_id=player_id, location_id=location_id, room=room)
    return ctx


async def leave(sd: SessionData, caster: str, room_io: object | None = None) -> None:
    sd.departing_player_id = caster
    with (
        patch("session_end.generate_session_summary", return_value=recap("Farewell")),
        patch("session_end.room_admin.remove_player"),
        patch("host_handoff.transfer_room"),
    ):
        await run_guest_departure(sd, caster, SimpleNamespace(room_io=room_io))
