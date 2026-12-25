"""A separate DispatchAgent keeps CityAgent within the strict-tool ceiling."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sample_fixtures import fake_location_content, mock_txn

from activity_tools import begin_activity, resolve_activity
from dispatch_agent import DISPATCH_TOOLS, DispatchAgent
from exploration_agent import EXPLORATION_TOOLS, ExplorationAgent
from movement_tools import _move_player_impl
from npc_presence import NPCPresence
from session_data import SessionData

_CITY_LOC = {
    "id": "accord_guild_hall",
    "name": "Guild Hall",
    "region_type": "city",
    "atmosphere": "busy",
    "exits": {"north": {"destination": "accord_training_hall"}},
}
_TRAINING_LOC = {
    "id": "accord_training_hall",
    "name": "Training Hall",
    "region_type": "city",
    "agent_context": "training",
    "atmosphere": "focused",
    "exits": {"south": {"destination": "accord_guild_hall"}},
}


def _make_context(location_id: str, current_agent: object) -> MagicMock:
    ctx = MagicMock()
    ctx.userdata = SessionData(player_id="player_1", location_id=location_id)
    ctx.session = MagicMock()
    ctx.session.current_agent = current_agent
    return ctx


def _move_mocks(current_loc: dict, dest_loc: dict):
    mock_db = MagicMock()
    mock_db.transaction = lambda: mock_txn(AsyncMock())
    mock_db.extract_exit_connections = MagicMock(return_value=[])
    mock_mutations = MagicMock()
    mock_mutations.update_player_location = AsyncMock()
    mock_mutations.upsert_map_progress = AsyncMock()
    mock_mutations.record_departure = AsyncMock()
    mock_queries = MagicMock()
    mock_queries.get_player = AsyncMock(return_value={"player_id": "player_1", "class": "skirmisher"})
    mock_queries.get_players_for_update = AsyncMock(
        side_effect=lambda ids, **_: {pid: {"player_id": "player_1", "class": "skirmisher"} for pid in ids}
    )
    mock_queries.get_active_player_quests = AsyncMock(return_value=[])
    mock_queries.get_npc_presence = AsyncMock(return_value=NPCPresence([], [], {}))
    mock_queries.get_unstarted_quests_by_giver = AsyncMock(return_value=[])
    mock_queries.get_npc_dispositions = AsyncMock(return_value={})
    mock_queries.get_targets_at_location = AsyncMock(return_value=[])
    mock_content = fake_location_content(current_loc, dest_loc)
    return mock_db, mock_mutations, mock_queries, mock_content


class TestDispatchAgentRegistration:
    def test_registers_the_activity_verbs(self):
        assert begin_activity in DISPATCH_TOOLS
        assert resolve_activity in DISPATCH_TOOLS

    def test_can_be_constructed(self):
        agent = DispatchAgent()
        assert isinstance(agent, DispatchAgent)


class TestCityToolBudget:
    def test_training_tools_left_city(self):
        assert begin_activity not in EXPLORATION_TOOLS
        assert resolve_activity not in EXPLORATION_TOOLS


class TestMovePlayerActivityHandoff:
    @pytest.mark.asyncio
    async def test_into_training_location_hands_off_to_training_agent(self):
        mock_db, mock_mutations, mock_queries, mock_content = _move_mocks(_CITY_LOC, _TRAINING_LOC)
        ctx = _make_context("accord_guild_hall", current_agent=None)
        with patch("movement_tools.publish_game_event", new_callable=AsyncMock):
            result = await _move_player_impl(
                ctx,
                destination_id="accord_training_hall",
                db_mod=mock_db,
                mutations=mock_mutations,
                queries=mock_queries,
                quest_queries=mock_queries,
                relationship_queries=mock_queries,
                content=mock_content,
            )
        assert isinstance(result, tuple), "entering a training location should hand off"
        assert isinstance(result[0], DispatchAgent)

    @pytest.mark.asyncio
    async def test_out_of_training_location_returns_region_agent(self, set_aethos_clock):
        set_aethos_clock(21)
        guild = {**_CITY_LOC, "conditions": {"time_night": {"atmosphere": "subdued"}}}
        mock_db, mock_mutations, mock_queries, mock_content = _move_mocks(_TRAINING_LOC, guild)
        ctx = _make_context("accord_training_hall", current_agent=MagicMock(spec=DispatchAgent))
        with patch("movement_tools.publish_game_event", new_callable=AsyncMock):
            result = await _move_player_impl(
                ctx,
                destination_id="accord_guild_hall",
                db_mod=mock_db,
                mutations=mock_mutations,
                queries=mock_queries,
                quest_queries=mock_queries,
                relationship_queries=mock_queries,
                content=mock_content,
            )
        assert isinstance(result, tuple), "leaving a training location should hand back"
        assert isinstance(result[0], ExplorationAgent)
        assert result[0]._agent_type == "city"
        assert any(
            "The atmosphere is subdued." in (getattr(item, "text_content", None) or "")
            for item in result[0].chat_ctx.items
        )

    @pytest.mark.asyncio
    async def test_out_of_training_across_region_returns_region_agent(self):
        # Synthetic exit: in real content you leave training to the guild hall first,
        # but this exercises the region_change-while-in-training logic branch directly.
        training_with_wild_exit = {
            **_TRAINING_LOC,
            "exits": {"north": {"destination": "greyvale_south_road"}},
        }
        wilderness = {
            "id": "greyvale_south_road",
            "name": "South Road",
            "region_type": "wilderness",
            "atmosphere": "open",
            "exits": {},
        }
        mock_db, mock_mutations, mock_queries, mock_content = _move_mocks(training_with_wild_exit, wilderness)
        ctx = _make_context("accord_training_hall", current_agent=MagicMock(spec=DispatchAgent))
        with patch("movement_tools.publish_game_event", new_callable=AsyncMock):
            result = await _move_player_impl(
                ctx,
                destination_id="greyvale_south_road",
                db_mod=mock_db,
                mutations=mock_mutations,
                queries=mock_queries,
                quest_queries=mock_queries,
                relationship_queries=mock_queries,
                content=mock_content,
            )
        assert isinstance(result, tuple), "leaving training into another region should hand off"
        assert isinstance(result[0], ExplorationAgent)
        assert result[0]._agent_type == "wilderness"

    @pytest.mark.asyncio
    async def test_same_context_city_move_does_not_hand_off(self):
        # Current location must expose an exit to the destination, else move_player
        # raises ToolError before the handoff logic runs.
        current_city = {**_CITY_LOC, "exits": {"east": {"destination": "accord_market_square"}}}
        other_city = {**_CITY_LOC, "id": "accord_market_square", "name": "Market Square"}
        mock_db, mock_mutations, mock_queries, mock_content = _move_mocks(current_city, other_city)
        ctx = _make_context("accord_guild_hall", current_agent=None)
        with patch("movement_tools.publish_game_event", new_callable=AsyncMock):
            result = await _move_player_impl(
                ctx,
                destination_id="accord_market_square",
                db_mod=mock_db,
                mutations=mock_mutations,
                queries=mock_queries,
                quest_queries=mock_queries,
                relationship_queries=mock_queries,
                content=mock_content,
            )
        assert isinstance(result, str), "a plain in-city move should not hand off"
