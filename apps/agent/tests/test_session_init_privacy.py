"""Player session initialization stays private across exploration handback."""

import pytest
from sample_fixtures import make_mock_room

import event_types as E
from event_bus import EventBus
from game_event_envelope import admit_game_event
from game_events import publish_game_event
from native_transport_probe import session_init_hydration


async def test_player_session_init_rejects_broadcast_before_delivery():
    room = make_mock_room()
    bus = EventBus()
    payload = session_init_hydration("private")
    admit_game_event(E.SESSION_INIT, payload)
    with pytest.raises(ValueError, match="Session initialization must target its player"):
        await publish_game_event(room, E.SESSION_INIT, payload, bus)
    room.local_participant.publish_data.assert_not_called()
    assert bus.drain() == []
