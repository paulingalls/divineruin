from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest
from quest_fixtures import quest_progress

from inventory_tools import _transact_impl
from movement_tools import _move_player_impl
from quest_tools import _update_quest_impl
from session_data import SessionData

SAMPLE_PLAYER = {
    "player_id": "player_1",
    "name": "Kael",
    "class": "warrior",
    "level": 1,
    "xp": 0,
    "hp": {"current": 25, "max": 25},
    "ac": 14,
    "attributes": {
        "strength": 14,
        "dexterity": 12,
        "constitution": 13,
        "intelligence": 10,
        "wisdom": 11,
        "charisma": 8,
    },
    "proficiencies": ["athletics", "stealth", "perception"],
    "saving_throw_proficiencies": ["strength", "constitution"],
    "equipment": {
        "main_hand": {
            "id": "longsword_guild",
            "name": "Longsword",
            "damage": "1d8",
            "damage_type": "slashing",
            "properties": [],
        }
    },
}

SAMPLE_LOCATION = {
    "id": "accord_guild_hall",
    "name": "Guild Hall",
    "description": "A hall.",
    "atmosphere": "busy",
    "key_features": [],
    "hidden_elements": [],
    "exits": {"south": {"destination": "accord_market_square"}},
    "tags": [],
    "conditions": {},
}

SAMPLE_QUEST = {
    "id": "greyvale_anomaly",
    "name": "The Greyvale Anomaly",
    "stages": [
        {"id": "s0", "objective": "Investigate.", "on_complete": {"xp": 50}},
        {
            "id": "s1",
            "objective": "Find source.",
            "on_complete": {"xp": 100, "rewards": [{"item": "research_tablet", "quantity": 1}]},
        },
        {"id": "s2", "objective": "Report.", "on_complete": {"xp": 150}},
    ],
}


def _make_context(player_id="player_1", location_id="accord_guild_hall", room=None):
    ctx = MagicMock()
    ctx.userdata = SessionData(player_id=player_id, location_id=location_id, room=room)
    return ctx


def _make_mock_room():
    room = MagicMock()
    room.local_participant = MagicMock()
    room.local_participant.publish_data = AsyncMock()
    return room


@asynccontextmanager
async def _failing_transaction():
    """A transaction mock that raises during commit (on __aexit__)."""
    raise RuntimeError("DB connection lost")
    yield  # pragma: no cover


def _make_failing_db():
    """Create a mock db module whose transaction always fails."""
    mock_db = MagicMock()
    mock_db.transaction = _failing_transaction
    return mock_db


class TestMovePlayerAtomicity:
    @pytest.mark.asyncio
    async def test_session_location_unchanged_on_db_failure(self):
        mock_content = MagicMock()
        mock_content.get_location = AsyncMock(return_value=SAMPLE_LOCATION)
        ctx = _make_context(location_id="accord_guild_hall")
        with pytest.raises(RuntimeError, match="DB connection lost"):
            await _move_player_impl(
                ctx,
                destination_id="accord_market_square",
                db_mod=_make_failing_db(),
                content=mock_content,
            )
        assert ctx.userdata.location_id == "accord_guild_hall"

    @pytest.mark.asyncio
    async def test_no_events_on_db_failure(self):
        mock_content = MagicMock()
        mock_content.get_location = AsyncMock(return_value=SAMPLE_LOCATION)
        room = _make_mock_room()
        ctx = _make_context(room=room)
        with pytest.raises(RuntimeError):
            await _move_player_impl(
                ctx,
                destination_id="accord_market_square",
                db_mod=_make_failing_db(),
                content=mock_content,
            )
        room.local_participant.publish_data.assert_not_called()


class TestRemoveInventoryAtomicity:
    @pytest.mark.asyncio
    async def test_no_events_on_txn_failure(self):
        mock_content = MagicMock()
        mock_content.get_item = AsyncMock(return_value={"id": "hp", "name": "Health Potion"})
        room = _make_mock_room()
        ctx = _make_context(room=room)
        with pytest.raises(RuntimeError):
            await _transact_impl(
                ctx,
                item_id="hp",
                delta=-1,
                db_mod=_make_failing_db(),
                content=mock_content,
            )
        room.local_participant.publish_data.assert_not_called()


class TestUpdateQuestAtomicity:
    @pytest.mark.asyncio
    async def test_no_events_on_txn_failure(self):
        mock_content = MagicMock()
        mock_content.get_quest = AsyncMock(return_value=SAMPLE_QUEST)
        room = _make_mock_room()
        ctx = _make_context(room=room)
        with pytest.raises(RuntimeError):
            await _update_quest_impl(
                ctx,
                quest_id="greyvale_anomaly",
                new_stage_id=0,
                db_mod=_make_failing_db(),
                content=mock_content,
            )
        room.local_participant.publish_data.assert_not_called()

    @pytest.mark.asyncio
    async def test_no_session_event_on_txn_failure(self):
        mock_content = MagicMock()
        mock_content.get_quest = AsyncMock(return_value=SAMPLE_QUEST)
        ctx = _make_context()
        with pytest.raises(RuntimeError):
            await _update_quest_impl(
                ctx,
                quest_id="greyvale_anomaly",
                new_stage_id=0,
                db_mod=_make_failing_db(),
                content=mock_content,
            )
        assert len(ctx.userdata.recent_events) == 0

    @pytest.mark.asyncio
    async def test_no_session_xp_metric_when_the_stage_rolls_back(self):
        """Fail after the grant, because pre-transaction failures cannot exercise metric rollback."""

        @asynccontextmanager
        async def _txn():
            yield MagicMock()

        mock_db = MagicMock()
        mock_db.transaction = _txn
        mock_content = MagicMock()
        mock_content.get_quest = AsyncMock(return_value=SAMPLE_QUEST)
        mock_content.get_item = AsyncMock(return_value=None)
        mock_queries = MagicMock()
        mock_queries.get_player_quest = AsyncMock(return_value=quest_progress(SAMPLE_QUEST["stages"], 0))
        mock_queries.get_player = AsyncMock(return_value=SAMPLE_PLAYER)
        mock_mutations = MagicMock()
        mock_mutations.update_player_xp = AsyncMock()
        mock_mutations.set_player_quest = AsyncMock(side_effect=RuntimeError("DB write failed"))

        ctx = _make_context()
        with pytest.raises(RuntimeError, match="DB write failed"):
            await _update_quest_impl(
                ctx,
                quest_id="greyvale_anomaly",
                new_stage_id=1,
                db_mod=mock_db,
                mutations=mock_mutations,
                queries=mock_queries,
                quest_queries=mock_queries,
                relationship_queries=mock_queries,
                content=mock_content,
            )
        assert ctx.userdata.session_xp_earned == 0
