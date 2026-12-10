from unittest.mock import AsyncMock, MagicMock

import pytest
from livekit.agents.llm import ToolError
from sample_fixtures import make_context

from errand_tools import _dispatch_companion_errand_impl

pytestmark = pytest.mark.shipped_pack_pending


def _queries(player_class="mage"):
    mod = MagicMock()
    mod.get_player = AsyncMock(
        return_value={"player_id": "player_1", "class": player_class, "flags": {"companion_met": True}}
    )
    return mod


def _mutations(activity_id="activity_err123"):
    mod = MagicMock()
    mod.create_async_activity = AsyncMock(return_value=activity_id)
    return mod


class TestDispatchGatesTheAssignedCompanion:
    """Assignment must resolve each player's companion independently."""

    @pytest.mark.asyncio
    async def test_caller_naming_kael_cannot_smuggle_sable_past_a_block(self):
        ctx = make_context()
        mutations = _mutations()
        with pytest.raises(ToolError, match="assigned companion is companion_sable"):
            await _dispatch_companion_errand_impl(
                ctx,
                "companion_kael",
                "social",
                "millhaven",
                queries_mod=_queries("beastcaller"),
                mutations_mod=mutations,
            )
        mutations.create_async_activity.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_mismatched_companion_is_refused_even_when_unblocked(self):
        ctx = make_context()
        with pytest.raises(ToolError, match="companion_lira is not this player's companion"):
            await _dispatch_companion_errand_impl(
                ctx,
                "companion_lira",
                "scout",
                "millhaven",
                queries_mod=_queries("mage"),
            )

    @pytest.mark.asyncio
    async def test_player_without_class_fails_loud(self):
        ctx = make_context()
        queries = MagicMock()
        queries.get_player = AsyncMock(return_value={"player_id": "player_1"})
        with pytest.raises(ToolError, match="no class"):
            await _dispatch_companion_errand_impl(
                ctx,
                "companion_kael",
                "scout",
                "millhaven",
                queries_mod=queries,
            )

    @pytest.mark.asyncio
    async def test_archetype_matching_no_companion_is_a_tool_error(self):
        """A raw ValueError must escape db_tool rather than masquerade as a database failure."""
        ctx = make_context()
        with pytest.raises(ToolError, match="matches 0 companions"):
            await _dispatch_companion_errand_impl(
                ctx,
                "companion_kael",
                "scout",
                "millhaven",
                queries_mod=_queries("necromancer"),
            )
