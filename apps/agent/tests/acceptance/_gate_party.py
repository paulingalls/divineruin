"""Connect a two-player party through the live membership lifecycle."""

from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

from livekit.rtc import RemoteParticipant
from pytest import MonkeyPatch
from sample_fixtures import make_mock_room

from participant_lifecycle import PartyLifecycle, _setup_party_join
from session_data import SessionData


async def connect_gate_party(
    session: SessionData, host: str, guest: str, monkeypatch: MonkeyPatch
) -> tuple[PartyLifecycle, RemoteParticipant]:
    lifecycle = _setup_party_join(make_mock_room(), session)
    session.multiplayer_owner = cast(Any, SimpleNamespace(lifecycle=lifecycle))
    monkeypatch.setattr(lifecycle, "_publish_member_snapshot", AsyncMock())
    participant = cast(RemoteParticipant, SimpleNamespace(identity=guest))
    lifecycle._on_connected(cast(RemoteParticipant, SimpleNamespace(identity=host)))
    lifecycle._on_connected(participant)
    assert await lifecycle.authorize(host) is not None
    assert await lifecycle.authorize(guest) is not None
    return lifecycle, participant
