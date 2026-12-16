from unittest.mock import AsyncMock, MagicMock

import pytest
from livekit.agents.llm import ToolError
from sample_fixtures import make_context

from errand_tools import _dispatch_companion_errand_impl


class TestDispatchGatesTheAssignedCompanion:
    @pytest.mark.asyncio
    async def test_player_without_class_fails_loud(self):
        ctx = make_context()
        queries = MagicMock()
        queries.get_player = AsyncMock(return_value={"player_id": "player_1"})
        with pytest.raises(ToolError, match="no class"):
            await _dispatch_companion_errand_impl(
                ctx,
                "fixture_rook",
                "scout",
                "fixture_outer_quay",
                queries_mod=queries,
            )
