"""A malformed agent metric cannot reach a saved recap or the room."""

from unittest.mock import AsyncMock, patch

import pytest
from sample_fixtures import make_mock_room

from session_data import SessionData
from session_end import run_session_end


@pytest.mark.asyncio
async def test_invalid_xp_refuses_to_save_or_publish() -> None:
    room = make_mock_room()
    sd = SessionData(player_id="player_1", location_id="accord_guild_hall", room=room)
    sd.record_player_metric(sd.primary_player_id, "xp_earned", 7)
    sd.player_summary_metrics[sd.primary_player_id]["xp_earned"] = "7"
    with (
        patch("session_summary._call_llm_summary", AsyncMock(return_value=None)),
        patch("db_activity_queries.get_session_story_moments", AsyncMock(return_value=[])),
        patch("db_mutations.save_session_summary", AsyncMock()) as save,
        patch("session_outcome.complete", AsyncMock()),
    ):
        with pytest.raises(ValueError, match=r"wire/session_summary\.schema\.json: .* /xp_earned:"):
            await run_session_end(sd)
    save.assert_not_awaited()
    room.local_participant.publish_data.assert_not_awaited()
