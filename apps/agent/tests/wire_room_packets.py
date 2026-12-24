"""Read the exact reliable game packets captured by a test room."""

from typing import Any
from unittest.mock import AsyncMock


def reliable_game_packets(room: Any, player_id: str) -> list[str]:
    publish = room.local_participant.publish_data
    assert isinstance(publish, AsyncMock)
    packets = []
    for call in publish.await_args_list:
        raw = call.args[0].decode()
        assert call.kwargs["reliable"] is True and call.kwargs["topic"] == "game_events"
        recipients = call.kwargs.get("destination_identities")
        assert recipients is None or recipients == [player_id], recipients
        packets.append(raw)
    return packets
