"""Tests for full round-trip handoff chains: City<->Combat and Creation->Onboarding->City."""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from _combat_end_fixtures import combat_end_mutations
from inventory_snapshot_fixture import snapshot_query
from sample_fixtures import SAMPLE_ENCOUNTER, SAMPLE_PLAYER, load_test_creature, make_db_mod
from sample_fixtures import make_context as _make_context

import event_types as E
from exploration_agent import ExplorationAgent
from session_data import SessionData


class TestRoundTrip:
    """Test the full CityAgent -> Combat -> CityAgent round-trip."""

    @pytest.mark.asyncio
    @patch("db_content_queries.get_loot_table", new_callable=AsyncMock, return_value={"drops": []})
    @patch("pricing_queries.get_economy_pricing", new_callable=AsyncMock, return_value={"silver_per_gold": 10})
    async def test_full_round_trip(self, _pricing, _loot):
        """Start combat -> end combat -> verify state transitions."""
        from combat_end import _end_combat_impl
        from combat_init import _start_combat_impl

        mock_mutations = combat_end_mutations()
        mock_mutations.save_combat_state = AsyncMock()
        mock_queries = MagicMock()
        mock_queries.get_player = AsyncMock(return_value=SAMPLE_PLAYER)
        mock_queries.get_player_inventory = AsyncMock(return_value=[])
        mock_queries.get_inventory_snapshot = snapshot_query([])
        mock_content = MagicMock()
        mock_content.load_creature_enemy = load_test_creature
        mock_content.get_location_terrain = AsyncMock(return_value="forest")
        mock_content.get_encounter_template = AsyncMock(return_value=SAMPLE_ENCOUNTER)

        ctx = _make_context(location_id="fixture_road")

        # Step 1: start_combat returns agent tuple and sets combat state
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
        assert ctx.userdata.in_combat is True

        # Step 2: end_combat returns agent tuple and clears combat state
        raw2 = await _end_combat_impl(ctx, outcome="victory", mutations=mock_mutations, db_mod=make_db_mod()[0])
        assert isinstance(raw2, tuple)
        _, json_str = raw2

        result = json.loads(json_str)
        assert result["outcome"] == "victory"
        assert result["xp_total"] == 100
        assert ctx.userdata.in_combat is False

        # Step 3: Location preserved through round trip
        assert ctx.userdata.location_id == "fixture_road"

    @pytest.mark.asyncio
    @patch("db_content_queries.get_loot_table", new_callable=AsyncMock, return_value={"drops": []})
    @patch("pricing_queries.get_economy_pricing", new_callable=AsyncMock, return_value={"silver_per_gold": 10})
    async def test_the_round_trip_does_not_end_the_session(self, _pricing, _loot):
        """AC1: a fight is a handoff, not a session end — no SESSION_END, no summary row.

        Drives the real lifecycle methods, not just the tool impls. ``on_exit`` IS the
        handoff: ``AgentActivity.drain`` awaits it whenever a tool returns a new agent
        (agent_activity.py:919-932), which is what ``start_combat`` does
        (combat_init.py:425), and ``end_combat`` then enters a fresh ExplorationAgent
        (combat_end.py:468).

        Both assertions are producer-agnostic, so the guard does not name the module the
        work happens to live in today: SESSION_END is read off ``sd.event_bus`` (every
        ``publish_game_event`` reaches it, game_events.py:62-64) and the summary write is
        patched at its own module. Only the LLM and DB edges of ``generate_session_summary``
        are stubbed, so the real summary path runs.
        """
        from combat_end import _end_combat_impl
        from combat_init import _start_combat_impl

        mock_mutations = combat_end_mutations()
        mock_mutations.save_combat_state = AsyncMock()
        mock_queries = MagicMock()
        mock_queries.get_player = AsyncMock(return_value=SAMPLE_PLAYER)
        mock_queries.get_player_inventory = AsyncMock(return_value=[])
        mock_queries.get_inventory_snapshot = snapshot_query([])
        mock_content = MagicMock()
        mock_content.load_creature_enemy = load_test_creature
        mock_content.get_location_terrain = AsyncMock(return_value="forest")
        mock_content.get_encounter_template = AsyncMock(return_value=SAMPLE_ENCOUNTER)

        room = MagicMock()
        room.isconnected.return_value = True
        room.local_participant.publish_data = AsyncMock()
        ctx = _make_context(location_id="fixture_road", room=room)
        sd = ctx.userdata
        session = MagicMock()
        session.userdata = sd

        exploration = ExplorationAgent(region_type="wilderness")
        with (
            patch.object(type(exploration), "session", property(lambda _self: session)),
            patch("exploration_agent.start_specialization_tap"),
            patch("exploration_agent.BackgroundProcess"),
            patch.object(ExplorationAgent, "_publish_session_init", new_callable=AsyncMock),
            patch("session_summary._call_llm_summary", new_callable=AsyncMock, return_value=None),
            patch(
                "db_activity_queries.get_session_story_moments",
                new_callable=AsyncMock,
                return_value=[],
            ),
            patch("db_mutations.save_session_summary", new_callable=AsyncMock) as mock_save,
        ):
            await exploration._enter()
            await _start_combat_impl(
                ctx,
                encounter_id="wolf_pack",
                encounter_description="Wolves!",
                mutations=mock_mutations,
                queries=mock_queries,
                relationship_queries=mock_queries,
                content=mock_content,
            )
            await exploration.on_exit()  # the handoff INTO combat

            await _end_combat_impl(ctx, outcome="victory", mutations=mock_mutations, db_mod=make_db_mod()[0])
            await ExplorationAgent(region_type="wilderness")._enter()  # the handback

        published = [e.event_type for e in sd.event_bus.drain()]
        assert E.SESSION_END not in published
        mock_save.assert_not_awaited()


@pytest.mark.usefixtures("stub_guided_creation_io")
class TestCreationOnboardingCityRoundTrip:
    """Test the full Creation -> GuidedSceneAgent -> CityAgent handoff chain."""

    @pytest.mark.asyncio
    @patch("creation_tools.db_session_queries.get_session_init_payload", new_callable=AsyncMock)
    @patch(
        "creation_tools.db_mutations.create_player",
        new_callable=AsyncMock,
        side_effect=lambda _pid, _account, data, **_kwargs: {**data, "companion": {"assigned_id": "fixture_kite"}},
    )
    async def test_finalize_returns_guided_scene_agent(self, mock_create_player, mock_get_payload):
        """finalize_character returns GuidedSceneAgent at beat 1."""
        from companion_profiles import get_companion_profile
        from creation_tools import finalize_character
        from guided_scene_agent import GuidedSceneAgent
        from session_data import CreationState

        mock_get_payload.return_value = {
            "character": {"name": "Aric"},
            "location": None,
            "quests": [],
            "inventory": [],
            "map_progress": [],
            "world_state": {"time": "dusk"},
        }

        cs = CreationState(
            phase="identity",
            race="human",
            class_choice="spy",
            deity="kaelen",
            name="Aric",
            backstory="A wanderer.",
        )
        ctx = MagicMock()
        ctx.userdata = SessionData(player_id="player_1", location_id="", creation_state=cs)

        agent, _json_str = await finalize_character._func(ctx)
        assert isinstance(agent, GuidedSceneAgent)
        assert agent.beat_id == "welcome"
        instructions = agent._instructions
        assert isinstance(instructions, str)
        assert "Kite" in instructions
        assert "Kite does not speak" in instructions
        assert "[" + get_companion_profile("fixture_kite").voice_id not in instructions
        assert "Rook" not in instructions
        assert "[FIXTURE_ROOK," not in instructions
