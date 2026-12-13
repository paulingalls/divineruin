from unittest.mock import AsyncMock, MagicMock

import pytest
from livekit.agents.voice import RunContext

from query_tools import _query_abilities_impl
from session_data import SessionData


@pytest.fixture
def mock_context():
    context = AsyncMock(spec=RunContext)
    session_data = AsyncMock(spec=SessionData)
    session_data.player_id = "test_player"
    session_data.acting_player_id = "test_player"
    session_data.location_id = "test_location"
    context.userdata = session_data
    return context


def _dependencies(*, player=None, known=None, active_variant=None):
    queries = MagicMock()
    queries.get_player = AsyncMock(return_value=player)
    persistence = MagicMock()
    persistence.get_character_abilities = AsyncMock(return_value=known or [])
    persistence.get_active_variant = AsyncMock(return_value=active_variant)
    library = MagicMock()
    library.get_known = AsyncMock(return_value=[])
    return queries, persistence, library


async def _read(context, dependencies):
    queries, persistence, library = dependencies
    return await _query_abilities_impl(context, queries=queries, persistence=persistence, character_spells_mod=library)
