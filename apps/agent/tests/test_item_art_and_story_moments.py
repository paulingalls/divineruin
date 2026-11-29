import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from livekit.agents.llm import ToolError

from session_data import SessionData


def _make_context(player_id="player_1", location_id="accord_guild_hall", room=None, session_id="session_abc"):
    ctx = MagicMock()
    ctx.userdata = SessionData(player_id=player_id, location_id=location_id, room=room)
    ctx.userdata.session_id = session_id
    return ctx


class TestRecordStoryMoment:
    async def test_invalid_moment_key(self):
        from session_tools import record_story_moment

        ctx = _make_context()
        with pytest.raises(ToolError, match="Invalid moment_key"):
            await record_story_moment._func(ctx, moment_key="invalid", description="test")

    async def test_records_combat_moment(self):
        from session_tools import _record_story_moment_impl

        mock_mutations = MagicMock()
        mock_mutations.save_story_moment = AsyncMock()
        mock_activities = MagicMock()
        mock_activities.count_session_story_moments = AsyncMock(return_value=0)

        ctx = _make_context()
        result = json.loads(
            await _record_story_moment_impl(
                ctx,
                moment_key="combat",
                description="The player struck down the hollow spider.",
                mutations=mock_mutations,
                activities=mock_activities,
            )
        )
        assert result["recorded"] is True
        assert result["moment_key"] == "combat"
        assert result["image_url"].startswith("/api/assets/images/story_")
        mock_mutations.save_story_moment.assert_called_once()
        call_kwargs = mock_mutations.save_story_moment.call_args
        assert call_kwargs[1]["template_id"] == "story_combat" or call_kwargs[0][4] == "story_combat"

    async def test_records_hollow_encounter(self):
        from session_tools import _record_story_moment_impl

        mock_mutations = MagicMock()
        mock_mutations.save_story_moment = AsyncMock()
        mock_activities = MagicMock()
        mock_activities.count_session_story_moments = AsyncMock(return_value=1)

        ctx = _make_context()
        result = json.loads(
            await _record_story_moment_impl(
                ctx,
                moment_key="hollow_encounter",
                description="Teal light spread.",
                mutations=mock_mutations,
                activities=mock_activities,
            )
        )
        assert result["recorded"] is True
        assert result["moment_key"] == "hollow_encounter"

    async def test_records_god_contact(self):
        from session_tools import _record_story_moment_impl

        mock_mutations = MagicMock()
        mock_mutations.save_story_moment = AsyncMock()
        mock_activities = MagicMock()
        mock_activities.count_session_story_moments = AsyncMock(return_value=2)

        ctx = _make_context()
        result = json.loads(
            await _record_story_moment_impl(
                ctx,
                moment_key="god_contact",
                description="Veythar's voice echoed.",
                mutations=mock_mutations,
                activities=mock_activities,
            )
        )
        assert result["recorded"] is True

    async def test_enforces_max_per_player(self):
        from session_tools import _record_story_moment_impl

        mock_mutations = MagicMock()
        mock_activities = MagicMock()
        mock_activities.count_session_story_moments = AsyncMock(return_value=3)

        ctx = _make_context()
        with pytest.raises(ToolError, match="Maximum 3 story moments"):
            await _record_story_moment_impl(
                ctx,
                moment_key="combat",
                description="Another fight.",
                mutations=mock_mutations,
                activities=mock_activities,
            )

    async def test_description_too_long(self):
        from session_tools import record_story_moment

        ctx = _make_context()
        with pytest.raises(ToolError, match="exceeds maximum length"):
            await record_story_moment._func(ctx, moment_key="combat", description="x" * 600)
