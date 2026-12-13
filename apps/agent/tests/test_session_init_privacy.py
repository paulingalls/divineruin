"""Player session initialization stays private across exploration handback."""

from unittest.mock import MagicMock

import pytest

import event_types as E
from game_events import publish_game_event

pytestmark = pytest.mark.shipped_pack_pending


async def test_player_session_init_rejects_broadcast_before_delivery():
    room = MagicMock()
    bus = MagicMock()
    with pytest.raises(ValueError, match="target its player"):
        await publish_game_event(room, E.SESSION_INIT, {"character": {"player_id": "private"}}, bus)
    room.local_participant.publish_data.assert_not_called()
    bus.publish.assert_not_called()
