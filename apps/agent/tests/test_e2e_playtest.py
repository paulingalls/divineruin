import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from inventory_snapshot_fixture import snapshot_query
from sample_fixtures import (
    SAMPLE_ENCOUNTER,
    SAMPLE_PLAYER,
    fake_location_content,
    load_test_creature,
    make_db_mod,
    mock_txn,
)

from exploration_agent import ExplorationAgent
from npc_presence import NPCPresence
from region_types import REGION_CITY, REGION_DUNGEON, REGION_WILDERNESS
from session_data import CombatParticipant, CombatState, CompanionState, SessionData


def _make_context(location_id: str, companion: CompanionState | None = None) -> MagicMock:
    ctx = MagicMock()
    ctx.userdata = SessionData(player_id="player_1", location_id=location_id)
    if companion:
        ctx.userdata.companion = companion
    ctx.session = MagicMock()
    ctx.session.current_agent = None
    return ctx


COMPANION = CompanionState(id="fixture_rook", name="Rook")


class TestNewPlayerHandoffChain:
    @pytest.mark.asyncio
    async def test_city_to_wilderness_to_dungeon_to_city(self):
        from movement_tools import _move_player_impl

        locations = {
            "accord_market_square": {
                "id": "accord_market_square",
                "name": "Market Square",
                "region_type": REGION_CITY,
                "exits": {"south": {"destination": "greyvale_south_road"}},
            },
            "greyvale_south_road": {
                "id": "greyvale_south_road",
                "name": "Greyvale South Road",
                "region_type": REGION_WILDERNESS,
                "description": "A dusty road.",
                "atmosphere": "windswept",
                "exits": {
                    "north": {"destination": "accord_market_square"},
                    "east": {"destination": "greyvale_ruins_entrance"},
                },
            },
            "greyvale_ruins_entrance": {
                "id": "greyvale_ruins_entrance",
                "name": "Ruins Entrance",
                "region_type": REGION_DUNGEON,
                "description": "Cold stone steps.",
                "atmosphere": "oppressive",
                "exits": {
                    "west": {"destination": "greyvale_south_road"},
                    "portal": {"destination": "accord_market_square"},
                },
            },
        }

        mock_db = MagicMock()
        mock_conn = AsyncMock()
        mock_db.transaction = lambda: mock_txn(mock_conn)
        mock_db.extract_exit_connections = MagicMock(return_value=[])
        mock_mutations = MagicMock()
        mock_mutations.update_player_location = AsyncMock()
        mock_mutations.upsert_map_progress = AsyncMock()
        mock_mutations.record_departure = AsyncMock()
        mock_queries = MagicMock()
        mock_queries.get_player = AsyncMock(return_value=SAMPLE_PLAYER)
        mock_queries.get_players_for_update = AsyncMock(
            side_effect=lambda ids, **_: {pid: SAMPLE_PLAYER for pid in ids}
        )
        mock_queries.get_targets_at_location = AsyncMock(return_value=[])
        mock_queries.get_npc_dispositions = AsyncMock(return_value={})
        mock_queries.get_active_player_quests = AsyncMock(return_value=[])
        mock_queries.get_npc_presence = AsyncMock(return_value=NPCPresence([], [], {}))
        mock_queries.get_unstarted_quests_by_giver = AsyncMock(return_value=[])
        mock_content = fake_location_content(*(dict(row, id=key) for key, row in locations.items()))

        agent = ExplorationAgent(initial_location="accord_market_square", region_type=REGION_CITY)

        ctx = _make_context("accord_market_square", companion=COMPANION)
        ctx.session.current_agent = agent
        with patch("movement_tools.publish_game_event", new_callable=AsyncMock):
            result = await _move_player_impl(
                ctx,
                "greyvale_south_road",
                db_mod=mock_db,
                mutations=mock_mutations,
                queries=mock_queries,
                quest_queries=mock_queries,
                relationship_queries=mock_queries,
                content=mock_content,
            )

        assert isinstance(result, str)  # no handoff on a region crossing
        assert ctx.session.current_agent is agent  # same instance persists
        assert agent._agent_type == REGION_WILDERNESS  # region updated in place
        assert ctx.userdata.location_id == "greyvale_south_road"
        assert ctx.userdata.companion is not None

        ctx.userdata.location_id = "greyvale_south_road"
        with patch("movement_tools.publish_game_event", new_callable=AsyncMock):
            result = await _move_player_impl(
                ctx,
                "greyvale_ruins_entrance",
                db_mod=mock_db,
                mutations=mock_mutations,
                queries=mock_queries,
                quest_queries=mock_queries,
                relationship_queries=mock_queries,
                content=mock_content,
            )

        assert isinstance(result, str)
        assert ctx.session.current_agent is agent
        assert agent._agent_type == REGION_DUNGEON
        assert ctx.userdata.location_id == "greyvale_ruins_entrance"

        locations["greyvale_ruins_exterior"] = {
            "id": "greyvale_ruins_exterior",
            "name": "Ruins Exterior",
            "region_type": REGION_WILDERNESS,
            "description": "Open air.",
            "atmosphere": "windswept",
            "exits": {},
        }
        ctx.userdata.location_id = "greyvale_ruins_entrance"
        with patch("movement_tools.publish_game_event", new_callable=AsyncMock):
            result = await _move_player_impl(
                ctx,
                "accord_market_square",
                db_mod=mock_db,
                mutations=mock_mutations,
                queries=mock_queries,
                quest_queries=mock_queries,
                relationship_queries=mock_queries,
                content=mock_content,
            )

        assert isinstance(result, str)
        assert ctx.session.current_agent is agent
        assert agent._agent_type == REGION_CITY

    @pytest.mark.asyncio
    async def test_companion_persists_across_handoffs(self):
        from movement_tools import _move_player_impl

        locations = {
            "accord_market_square": {
                "id": "accord_market_square",
                "name": "Market Square",
                "region_type": REGION_CITY,
                "exits": {"south": {"destination": "greyvale_south_road"}},
            },
            "greyvale_south_road": {
                "id": "greyvale_south_road",
                "name": "South Road",
                "region_type": REGION_WILDERNESS,
                "description": "Road.",
                "atmosphere": "open",
                "exits": {"north": {"destination": "accord_market_square"}},
            },
        }

        mock_db = MagicMock()
        mock_conn = AsyncMock()
        mock_db.transaction = lambda: mock_txn(mock_conn)
        mock_db.extract_exit_connections = MagicMock(return_value=[])
        mock_mutations = MagicMock()
        mock_mutations.update_player_location = AsyncMock()
        mock_mutations.upsert_map_progress = AsyncMock()
        mock_mutations.record_departure = AsyncMock()
        mock_queries = MagicMock()
        mock_queries.get_player = AsyncMock(return_value=SAMPLE_PLAYER)
        mock_queries.get_players_for_update = AsyncMock(
            side_effect=lambda ids, **_: {pid: SAMPLE_PLAYER for pid in ids}
        )
        mock_queries.get_targets_at_location = AsyncMock(return_value=[])
        mock_queries.get_npc_dispositions = AsyncMock(return_value={})
        mock_queries.get_active_player_quests = AsyncMock(return_value=[])
        mock_queries.get_npc_presence = AsyncMock(return_value=NPCPresence([], [], {}))
        mock_queries.get_unstarted_quests_by_giver = AsyncMock(return_value=[])
        mock_content = fake_location_content(*(dict(row, id=key) for key, row in locations.items()))

        agent = ExplorationAgent(initial_location="accord_market_square", region_type=REGION_CITY)
        ctx = _make_context("accord_market_square", companion=COMPANION)
        ctx.session.current_agent = agent
        with patch("movement_tools.publish_game_event", new_callable=AsyncMock):
            result = await _move_player_impl(
                ctx,
                "greyvale_south_road",
                db_mod=mock_db,
                mutations=mock_mutations,
                queries=mock_queries,
                quest_queries=mock_queries,
                relationship_queries=mock_queries,
                content=mock_content,
            )

        assert isinstance(result, str)  # no handoff
        assert ctx.session.current_agent is agent
        assert agent._agent_type == REGION_WILDERNESS
        assert ctx.userdata.companion is not None
        assert ctx.userdata.companion.name == "Rook"


class TestCombatRoundTrip:
    @pytest.mark.asyncio
    async def test_wilderness_combat_returns_to_wilderness(
        self,
        mock_combat_agent_factory,
    ):
        from combat_end import _end_combat_impl
        from combat_init import _start_combat_impl

        mock_mutations = MagicMock()
        mock_mutations.save_combat_state = AsyncMock()
        mock_mutations.delete_combat_state = AsyncMock()
        mock_queries = MagicMock()
        mock_queries.get_player = AsyncMock(return_value=SAMPLE_PLAYER)
        mock_queries.get_player_inventory = AsyncMock(return_value=[])
        mock_queries.get_inventory_snapshot = snapshot_query([])
        mock_content = MagicMock()
        mock_content.load_creature_enemy = load_test_creature
        mock_content.get_location_terrain = AsyncMock(return_value="forest")
        mock_content.get_encounter_template = AsyncMock(return_value=SAMPLE_ENCOUNTER)

        ctx = _make_context("greyvale_south_road", companion=COMPANION)
        ctx.session.current_agent = MagicMock()
        ctx.session.current_agent._agent_type = REGION_WILDERNESS

        raw = await _start_combat_impl(
            ctx,
            encounter_id="wolf_pack",
            encounter_description="Wolves!",
            mutations=mock_mutations,
            queries=mock_queries,
            relationship_queries=mock_queries,
            content=mock_content,
        )
        assert isinstance(raw, tuple)
        assert ctx.userdata.pre_combat_agent_type == REGION_WILDERNESS

        ctx.userdata.combat_state = CombatState(
            combat_id="c1",
            participants=[
                CombatParticipant(
                    id="dire_wolf_1",
                    name="Dire Wolf",
                    type="enemy",
                    initiative=10,
                    hp_current=0,
                    hp_max=15,
                    ac=14,
                    attributes={"strength": 16},
                    action_pool=[],
                    xp_value=100,
                )
            ],
            initiative_order=["dire_wolf_1"],
            location_id="greyvale_south_road",
        )

        with patch("combat_events.publish_game_event", new_callable=AsyncMock):
            with patch("combat_end._publish_sounds", new_callable=AsyncMock):
                result = await _end_combat_impl(ctx, "victory", mutations=mock_mutations, db_mod=make_db_mod()[0])

        assert isinstance(result, tuple)
        agent, json_str = result
        assert isinstance(agent, ExplorationAgent)
        assert agent._agent_type == REGION_WILDERNESS
        data = json.loads(json_str)
        assert data["outcome"] == "victory"
        assert data["xp_total"] > 0


class TestReturningPlayerDispatch:
    @pytest.mark.asyncio
    async def test_dispatch_city_region(self):
        from gameplay_agent import create_gameplay_agent

        agent = create_gameplay_agent(REGION_CITY, "accord_guild_hall")
        assert isinstance(agent, ExplorationAgent)
        assert agent._agent_type == REGION_CITY

    @pytest.mark.asyncio
    async def test_dispatch_wilderness_region(self):
        from gameplay_agent import create_gameplay_agent

        agent = create_gameplay_agent(REGION_WILDERNESS, "greyvale_south_road")
        assert isinstance(agent, ExplorationAgent)
        assert agent._agent_type == REGION_WILDERNESS

    @pytest.mark.asyncio
    async def test_dispatch_dungeon_region(self):
        from gameplay_agent import create_gameplay_agent

        agent = create_gameplay_agent(REGION_DUNGEON, "greyvale_ruins_entrance")
        assert isinstance(agent, ExplorationAgent)
        assert agent._agent_type == REGION_DUNGEON

    @pytest.mark.asyncio
    async def test_dispatch_with_companion(self):
        from gameplay_agent import create_gameplay_agent

        agent = create_gameplay_agent(REGION_CITY, "accord_guild_hall", companion=COMPANION)
        assert isinstance(agent, ExplorationAgent)
        assert agent._agent_type == REGION_CITY


class TestReconnectionAllAgentTypes:
    def test_registers_for_prologue(self):
        from participant_lifecycle import _setup_reconnection

        room = MagicMock()
        session = MagicMock()
        sd = SessionData(player_id="p1", location_id="")  # no background process yet

        _setup_reconnection(room, session, sd, MagicMock())
        on_calls = [call.args[0] for call in room.on.call_args_list]
        assert "participant_disconnected" in on_calls
        assert "participant_connected" in on_calls

    def test_registers_for_gameplay(self):
        from participant_lifecycle import _setup_reconnection

        room = MagicMock()
        session = MagicMock()
        sd = SessionData(player_id="p1", location_id="accord_guild_hall")
        sd.background = MagicMock()

        _setup_reconnection(room, session, sd, MagicMock())
        on_calls = [call.args[0] for call in room.on.call_args_list]
        assert "participant_disconnected" in on_calls
        assert "participant_connected" in on_calls
