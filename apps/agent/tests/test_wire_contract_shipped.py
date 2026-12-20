"""The shared event fixture anchors both languages; neither side may invent the other publisher or parser shape."""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from _wire_contract_fixtures import _captured_wire
from sample_fixtures import (
    fake_location_content,
)
from test_wire_contract import FIXTURE

import companion_cue_events
import db_session_queries
import event_types
from game_events import publish_game_event
from session_data import CompanionState

# Certifies shipped companion identities and the real session-init projection.
pytestmark = pytest.mark.pack_acceptance


@pytest.mark.asyncio
async def test_companion_cue_serializes_to_fixture_without_event_bus() -> None:
    expected = FIXTURE["events"]["companion_cue"]
    sd = MagicMock()
    companion = CompanionState(id="companion_sable", name="Sable")

    with patch("companion_cue_events.publish_game_event", new_callable=AsyncMock) as pub:
        await companion_cue_events.publish_companion_cue(sd, companion)

    assert _captured_wire(pub) == expected
    call = pub.await_args
    assert call is not None
    assert call.args == (sd.room, event_types.COMPANION_CUE, {"voice_id": expected["voice_id"]})
    assert call.kwargs == {}


async def test_session_init_builder_publishes_shared_world_state(monkeypatch: pytest.MonkeyPatch) -> None:

    expected = FIXTURE["events"]["patron_session_init"]
    player = {**expected["character"], "class": "warrior", "companion": {"assigned_id": "companion_sable"}}
    player_id = player["player_id"]
    locations = fake_location_content(expected["location"])
    expected_location = locations.get_all_locations.return_value[expected["location"]["id"]]
    monkeypatch.setattr(db_session_queries.db_content_queries, "get_location", locations.get_location)
    monkeypatch.setattr(db_session_queries.db_content_queries, "get_all_locations", locations.get_all_locations)
    for owner, name, result in (
        (db_session_queries.db_queries, "get_player_at_patron_revision", (player, expected["patron_revision"])),
        (
            db_session_queries.db_queries,
            "get_inventory_snapshot",
            {key: expected[key] for key in ("player_id", "inventory_revision", "inventory")},
        ),
        (db_session_queries.db_quest_queries, "get_active_player_quests", []),
        (db_session_queries.db_activity_queries, "get_player_map_progress", []),
        (db_session_queries.character_spells, "get_known", []),
    ):
        monkeypatch.setattr(owner, name, AsyncMock(return_value=result))

    room = MagicMock()
    room.isconnected.return_value = True
    publish = room.local_participant.publish_data = AsyncMock()
    payload = await db_session_queries.get_session_init_payload(player_id, world_time="morning")
    await publish_game_event(room, event_types.SESSION_INIT, payload, destination_identities=[player_id])

    publish.assert_awaited_once()
    assert publish.await_args is not None
    wire = json.loads(publish.await_args.args[0])
    assert wire["type"] == expected["type"] == event_types.SESSION_INIT
    assert wire["world_state"] == expected["world_state"] == {"time": "morning"}
    assert wire["location"] == expected_location
    assert wire["character"]["player_id"] == player_id
    assert publish.await_args.kwargs["destination_identities"] == [player_id]
