"""The shared event fixture anchors both languages; neither side may invent the other publisher or parser shape."""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sample_fixtures import (
    fake_location_content,
)
from test_wire_contract import FIXTURE

import companion_cue_events
import db_session_queries
import event_types
from game_events import publish_game_event
from session_data import CompanionState

# Certifies shared Sable and Veythar vectors through real wire producers.
pytestmark = pytest.mark.pack_acceptance


def _captured_wire(pub: AsyncMock) -> dict:
    """Reconstruct the top-level wire object from a captured publish_game_event call.

    publish_game_event(room, event_type, payload, event_bus) flat-merges
    {"type": event_type, **payload} onto the data channel (game_events.py).
    """
    assert pub.await_args is not None, "publish_game_event was never awaited"
    _room, event_type, payload, *_ = pub.await_args.args
    return {"type": event_type, **payload}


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


async def test_patron_wire_uses_projection_and_rejects_malformed_before_delivery():
    import game_events
    from patron_ability_events import snapshot

    initial = FIXTURE["events"]["patron_session_init"]
    player = initial["character"]
    payload = snapshot(player["player_id"], player, initial["patron_revision"])
    room = MagicMock()
    room.isconnected.return_value = True
    room.local_participant.publish_data = AsyncMock()
    bus = MagicMock()
    await game_events.publish_game_event(
        room,
        event_types.PATRON_ABILITIES_UPDATED,
        payload,
        bus,
        destination_identities=[player["player_id"]],
    )
    assert room.local_participant.publish_data.await_args is not None
    assert (
        json.loads(room.local_participant.publish_data.await_args.args[0])
        == FIXTURE["events"]["patron_abilities_updated"]
    )
    assert payload["abilities"] == initial["abilities"]
    room.local_participant.publish_data.reset_mock()
    bus.reset_mock()
    for key, field in (
        ("malformed_patron_snapshot", "spent"),
        ("unknown_tier_patron_snapshot", "tier"),
        ("malformed_patron_revision", "revision"),
    ):
        bad = {k: v for k, v in FIXTURE[key].items() if k != "type"}
        with pytest.raises(ValueError, match=field):
            await game_events.publish_game_event(
                room, event_types.PATRON_ABILITIES_UPDATED, bad, bus, destination_identities=[player["player_id"]]
            )
        room.local_participant.publish_data.assert_not_awaited()
        bus.publish.assert_not_called()

    player = {**player, "patron_gifts": {"veythar_lorekeepers_library": {"spent": True}}}
    await game_events.publish_game_event(
        room,
        event_types.PATRON_ABILITIES_UPDATED,
        snapshot(player["player_id"], player, 1),
        bus,
        destination_identities=[player["player_id"]],
    )
    assert room.local_participant.publish_data.await_args is not None
    assert json.loads(room.local_participant.publish_data.await_args.args[0]) == FIXTURE["patron_spent_snapshot"]


async def test_session_init_builder_publishes_shared_world_state(monkeypatch: pytest.MonkeyPatch) -> None:

    expected = FIXTURE["events"]["patron_session_init"]
    player = {**expected["character"], "class": "warrior"}
    player_id = player["player_id"]
    locations = fake_location_content(expected["location"])
    expected_location = locations.get_all_locations.return_value[expected["location"]["id"]]
    monkeypatch.setattr(db_session_queries.db_content_queries, "get_location", locations.get_location)
    monkeypatch.setattr(db_session_queries.db_content_queries, "get_all_locations", locations.get_all_locations)
    for owner, name, result in (
        (db_session_queries.db_queries, "get_player_at_patron_revision", (player, expected["patron_revision"])),
        (db_session_queries.db_queries, "get_inventory_snapshot", {}),
        (db_session_queries.db_queries, "get_active_player_quests", []),
        (db_session_queries.db_activity_queries, "get_player_map_progress", {}),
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
