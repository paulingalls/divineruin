from unittest.mock import AsyncMock, patch

import pytest

from check_discovery import _check_discover_impl
from tools._discover_fixtures import _make_discover_mocks, _roll
from tools._discover_fixtures import mock_discovery_events as mock_discovery_events
from tools._helpers import _make_context


class TestDiscoverLockoutOrdering:
    """Persist before locking out discovery so a rollback leaves the element retryable."""

    @pytest.mark.asyncio
    async def test_persist_failure_leaves_element_reattemptable(self, mock_discovery_events):
        content, queries, mutations = _make_discover_mocks()
        mutations.set_player_flag = AsyncMock(side_effect=RuntimeError("db down"))
        ctx = _make_context(location_id="test_location")
        with patch("check_resolution.dice_roll", return_value=_roll(15)):  # >= dc 12 -> success -> persist
            with pytest.raises(RuntimeError):
                await _check_discover_impl(
                    ctx,
                    "perception",
                    "bookshelf",
                    content=content,
                    queries=queries,
                    quest_queries=queries,
                    relationship_queries=queries,
                    mutations=mutations,
                )
        assert "player_1:perception:secret_door" not in ctx.userdata.attempted_discoveries
