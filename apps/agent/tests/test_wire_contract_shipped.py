"""The shared event fixture anchors both languages; neither side may invent the other publisher or parser shape."""

import json
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from _wire_contract_fixtures import _captured_wire
from acceptance.seeds import seed_player
from pack_files import town_location
from test_wire_contract import FIXTURE
from wire_session_init_packets import capture

import companion_cue_events
import db_session_queries
import event_types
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


async def test_session_init_builder_publishes_shared_world_state(dev_db_pool) -> None:
    player_id = f"wire-shipped-{uuid4()}"
    location_id = town_location()
    await seed_player(dev_db_pool, player_id=player_id, class_="warrior", location_id=location_id)
    try:
        raw_location = await dev_db_pool.fetchval("SELECT data FROM locations WHERE id = $1", location_id)
        payload = await db_session_queries.get_session_init_payload(player_id)
        wire = json.loads(await capture(payload))
        assert wire["world_state"] == {"time": "morning"}
        expected_location = json.loads(raw_location)
        del expected_location["conditions"]
        expected_location.pop("open_sky", None)
        assert wire["location"] == expected_location
    finally:
        await dev_db_pool.execute("DELETE FROM players WHERE player_id = $1", player_id)
