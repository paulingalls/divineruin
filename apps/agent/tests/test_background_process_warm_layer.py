import time
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from background_process import BackgroundProcess
from bg_speech import PendingSpeech, SpeechPriority
from exploration_agent import ExplorationAgent
from npc_presence import NPCPresence
from session_data import CompanionState, SessionData


@contextmanager
def _mock_db_for_warm_layer(quests=None, location=None, npcs=None, training=None):
    """Mock the DB calls used by _rebuild_warm_layer."""
    with (
        patch("db_quest_queries.get_player_quest_decisions", new_callable=AsyncMock, return_value={}),
        patch("background_process.db_queries.get_player", new_callable=AsyncMock, return_value=None),
        patch("background_process.db_activity_queries.get_player_activities", new_callable=AsyncMock, return_value=[]),
        patch("db_quest_queries.get_active_player_quests", new_callable=AsyncMock, return_value=quests or []),
        patch("background_process.db_content_queries.get_location", new_callable=AsyncMock, return_value=location),
        patch(
            "background_process.db_queries.get_npc_presence",
            new_callable=AsyncMock,
            return_value=NPCPresence([], npcs or [], {}),
        ),
        patch(
            "background_process.db_training.get_player_active_training_activities",
            new_callable=AsyncMock,
            return_value=training or [],
        ),
    ):
        yield


class TestWarmLayerRebuild:
    @pytest.mark.asyncio
    async def test_handoff_rebuild_queries_new_primary_and_discards_old_cache(self):
        sd = SessionData(player_id="host", location_id="tavern")
        sd.party.members.append(SessionData(player_id="p2", location_id="tavern").party.primary)
        agent = MagicMock()
        agent.static_prompt.return_value = "STATIC"
        agent.update_instructions = AsyncMock()
        session = MagicMock(current_agent=agent)
        bp = BackgroundProcess(session, sd)
        bp._quest_cache = [{"id": "host-quest"}]
        bp._speech_queue = [
            PendingSpeech(priority=SpeechPriority.CRITICAL, instructions="Old host's patron", recipient_id="host"),
            PendingSpeech(priority=SpeechPriority.IMPORTANT, instructions="Party warning"),
        ]
        bp._last_warm_layer = "host warm"
        sd.handoff_primary("host")
        with (
            _mock_db_for_warm_layer(location={"name": "Tavern"}),
            patch("db_quest_queries.get_active_player_quests", new_callable=AsyncMock, return_value=[]) as quests,
            patch(
                "background_process.db_training.get_player_active_training_activities",
                new_callable=AsyncMock,
                return_value=[],
            ) as training,
            patch("background_process.build_warm_layer", new_callable=AsyncMock, return_value="p2 warm") as build,
        ):
            await bp.primary_changed()
        quests.assert_awaited_once_with("p2")
        training.assert_awaited_once_with("p2")
        assert build.await_args is not None and build.await_args.args[:2] == ("tavern", "p2")
        assert bp._quest_cache == []
        assert [speech.instructions for speech in bp._speech_queue] == ["Party warning"]
        assert bp._last_warm_layer == "p2 warm"

    @pytest.mark.asyncio
    async def test_handoff_reports_failed_warm_rebuild(self):
        bp = BackgroundProcess(MagicMock(), SessionData(player_id="p2", location_id="tavern"))
        with (
            _mock_db_for_warm_layer(),
            patch("db_content_queries.get_location", side_effect=OSError("DB down")),
            pytest.raises(RuntimeError, match="Primary hand-off could not rebuild the warm layer"),
        ):
            await bp.primary_changed()

    @pytest.mark.parametrize("crossing", ["build", "apply"])
    @pytest.mark.asyncio
    async def test_handoff_during_rebuild_does_not_publish_old_host_quests(self, crossing):
        sd = SessionData(player_id="host", location_id="tavern")
        sd.party.members.append(SessionData(player_id="p2", location_id="tavern").party.primary)
        agent = MagicMock(static_prompt=lambda _: "STATIC", update_instructions=AsyncMock())
        bp = BackgroundProcess(MagicMock(current_agent=agent), sd)
        quest = {
            "quest_id": "host-quest",
            "quest_name": "The gate",
            "type": "main",
            "updated_at": None,
            "stages": [{"id": 0, "objective": "Open the gate"}],
        }

        async def render(*args, **kwargs):
            if crossing == "build":
                sd.handoff_primary("host")
            return "old host warm"

        async def apply(_instructions):
            if crossing == "apply":
                sd.handoff_primary("host")

        agent.update_instructions.side_effect = apply
        with (
            _mock_db_for_warm_layer(quests=[quest]),
            patch("background_process.build_warm_layer", side_effect=render),
        ):
            rebuilt = await bp._rebuild_warm_layer()
        assert sd.primary_player_id == "p2"
        if crossing == "build":
            agent.update_instructions.assert_not_awaited()
        else:
            agent.update_instructions.assert_awaited_once()
        assert bp._quest_cache == []
        assert not bp._guidance.has_objectives
        assert not rebuilt

    @pytest.mark.asyncio
    async def test_rebuild_warm_layer_updates_agent_instructions(self):
        mock_agent = MagicMock()
        mock_agent.update_instructions = AsyncMock()
        mock_agent._agent_type = "city"
        mock_agent.static_prompt = MagicMock(return_value="STATIC")
        mock_session = MagicMock()
        mock_session.current_agent = mock_agent
        mock_sd = MagicMock()
        mock_sd.location_id = "tavern"
        mock_sd.player_id = "p1"
        mock_sd.primary_player_id = "p1"
        mock_sd.combat_state = None
        # A real CompanionState, not a MagicMock: the static layer renders the companion
        # section from the catalog profile, so a mock id raises "Unknown companion".
        mock_sd.companion = CompanionState(id="fixture_rook", name="Rook")

        bp = BackgroundProcess(mock_session, mock_sd)

        mock_location = {"name": "Tavern"}
        mock_npcs = [{"id": "npc1", "name": "Barkeep"}]

        with _mock_db_for_warm_layer(location=mock_location, npcs=mock_npcs):
            with patch("background_process.build_warm_layer", new_callable=AsyncMock) as mock_build:
                with patch("background_process.build_full_prompt") as mock_full:
                    mock_build.return_value = "warm layer content"
                    mock_full.return_value = "full prompt"

                    await bp._rebuild_warm_layer()

                    mock_build.assert_awaited_once_with(
                        "tavern",
                        "p1",
                        "morning",
                        companion=mock_sd.companion,
                        quests=[],
                        corruption_level=mock_sd.corruption_level,
                        location=mock_location,
                        npcs_raw=mock_npcs,
                        away_npcs=[],
                        npc_locations={},
                        scene_cache=None,
                        training_by_player={"p1": []},
                        scene_contexts={},
                        party_member_ids=mock_sd.present_member_ids,
                        quest_decisions={},
                        hallucinations=[],
                        resolved_activities_by_player={},
                        players={},
                    )
                    mock_agent.update_instructions.assert_awaited_once_with("full prompt")
                    assert bp._last_warm_layer == "warm layer content"
                    assert mock_sd.cached_location_name == "Tavern"
                    assert mock_sd.cached_npc_names == ["Barkeep"]

    @pytest.mark.asyncio
    async def test_rebuild_warm_layer_skips_if_unchanged(self):
        mock_agent = MagicMock()
        mock_session = MagicMock()
        mock_session.current_agent = mock_agent
        mock_sd = MagicMock()
        mock_sd.location_id = "tavern"
        mock_sd.player_id = "p1"
        mock_sd.combat_state = None

        bp = BackgroundProcess(mock_session, mock_sd)
        bp._last_warm_layer = "same content"
        # Same TARGET too: the dedupe is (warm, agent), so a fresh process with no target yet
        # would apply even an unchanged layer.
        bp._last_target = mock_agent

        with _mock_db_for_warm_layer(location={"name": "Tavern"}):
            with patch("background_process.build_warm_layer", new_callable=AsyncMock) as mock_build:
                with patch("background_process.build_full_prompt") as mock_full:
                    mock_build.return_value = "same content"

                    await bp._rebuild_warm_layer()

                    mock_full.assert_not_called()

    @pytest.mark.asyncio
    async def test_unchanged_warm_layer_still_reaches_a_new_agent(self):
        """A handoff must not append duplicate warm instructions to the cached prefix."""
        mock_sd = MagicMock()
        mock_sd.location_id = "tavern"
        mock_sd.player_id = "p1"
        mock_sd.combat_state = None
        mock_sd.companion = None

        first, second = MagicMock(), MagicMock()
        for agent in (first, second):
            agent.update_instructions = AsyncMock()
            agent.static_prompt = MagicMock(return_value="STATIC")
        mock_session = MagicMock()
        mock_session.current_agent = first

        bp = BackgroundProcess(mock_session, mock_sd)

        with _mock_db_for_warm_layer(location={"name": "Tavern"}):
            with patch("background_process.build_warm_layer", new_callable=AsyncMock) as mock_build:
                mock_build.return_value = "unchanged warm layer"
                await bp._rebuild_warm_layer()
                mock_session.current_agent = second
                await bp._rebuild_warm_layer()

        second.update_instructions.assert_awaited_once()
        assert "unchanged warm layer" in second.update_instructions.await_args[0][0]

    @pytest.mark.asyncio
    async def test_rebuild_warm_layer_handles_exception(self):
        mock_session = MagicMock()
        mock_sd = MagicMock()
        mock_sd.location_id = "tavern"
        mock_sd.player_id = "p1"
        mock_sd.combat_state = None

        bp = BackgroundProcess(mock_session, mock_sd)
        bp._last_warm_layer = "old content"

        with _mock_db_for_warm_layer():
            with patch(
                "background_process.db_content_queries.get_location",
                new_callable=AsyncMock,
                side_effect=OSError("DB down"),
            ):
                await bp._rebuild_warm_layer()

                assert bp._last_warm_layer == "old content"

    @pytest.mark.asyncio
    async def test_static_layer_rerenders_when_the_bound_companion_changes(self):
        """Use a real agent so companion identity participates in the actual prompt cache."""
        mock_session = MagicMock()
        mock_session.current_agent = ExplorationAgent()
        sd = SessionData(player_id="p1", location_id="tavern")
        sd.companion = CompanionState(id="fixture_rook", name="Rook")

        bp = BackgroundProcess(mock_session, sd)

        with _mock_db_for_warm_layer(location={"name": "Tavern"}):
            with patch("background_process.build_warm_layer", new_callable=AsyncMock) as mock_build:
                with patch("background_process.build_full_prompt", side_effect=lambda static, warm: static):
                    mock_build.return_value = "warm one"
                    await bp._rebuild_warm_layer()
                    assert "## Companion — Rook" in bp._cached_static

                    sd.companion = CompanionState(id="fixture_kite", name="Kite")
                    mock_build.return_value = "warm two"
                    await bp._rebuild_warm_layer()

        assert "## Companion — Kite" in bp._cached_static
        assert "## Companion — Rook" not in bp._cached_static


class TestPendingSpeech:
    def test_pending_speech_orders_by_priority(self):
        low = PendingSpeech(priority=SpeechPriority.ROUTINE, instructions="low")
        mid = PendingSpeech(priority=SpeechPriority.IMPORTANT, instructions="mid")
        high = PendingSpeech(priority=SpeechPriority.CRITICAL, instructions="high")

        speeches = [low, mid, high]
        assert max(speeches) == high
        assert min(speeches) == low

    def test_pending_speech_includes_timestamp(self):
        before = time.time()
        speech = PendingSpeech(priority=SpeechPriority.ROUTINE, instructions="test")
        after = time.time()

        assert before <= speech.created <= after
