import contextlib
import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from session_outcome_fixture import isolated_outcome_startup as isolated_outcome_startup
from speech_handles import completed_handle

from agent import _extract_player_id
from base_agent import TTS_NUM_CHANNELS, TTS_SAMPLE_RATE, BaseGameAgent, _silence
from exploration_agent import ExplorationAgent
from session_versions import SessionVersions


class _TestAgent(BaseGameAgent):
    """Minimal BaseGameAgent subclass for testing voice pipeline methods."""

    def __init__(self):
        super().__init__(instructions="test", tools=[])


class TestTTSNode:
    @pytest.mark.asyncio
    async def test_tts_node_marks_latency_milestones(self):
        agent = _TestAgent()

        async def mock_text_stream():
            yield "Hello world"

        mock_model_settings = MagicMock()

        with patch("base_agent.parse_dialogue_stream") as mock_parse:
            mock_segment = MagicMock()
            mock_segment.character = "narrator"
            mock_segment.emotion = "neutral"
            mock_segment.text = "Hello world."

            async def mock_segments():
                yield mock_segment

            mock_parse.return_value = mock_segments()

            with patch("base_agent._make_tts") as mock_make_tts:
                mock_tts = MagicMock()
                mock_stream = MagicMock()
                mock_stream.__aenter__ = AsyncMock(return_value=mock_stream)
                mock_stream.__aexit__ = AsyncMock()

                async def mock_frames():
                    yield MagicMock(frame=MagicMock())

                mock_stream.__aiter__ = lambda self: mock_frames()
                mock_tts.synthesize.return_value = mock_stream
                mock_make_tts.return_value = mock_tts

                with patch.object(agent._turn_timer, "mark") as mock_mark:
                    with patch.object(agent._turn_timer, "finish") as mock_finish:
                        frames = []
                        async for frame in agent.tts_node(mock_text_stream(), mock_model_settings):
                            frames.append(frame)

                        assert any(call[0][0] == "tts_start" for call in mock_mark.call_args_list)
                        assert any(call[0][0] == "tts_first_byte" for call in mock_mark.call_args_list)
                        mock_finish.assert_called_once()


class TestAudioHelpers:
    def test_silence_generates_correct_frame_length(self):
        frame = _silence(1.0)  # 1 second

        expected_samples = TTS_SAMPLE_RATE * 1
        assert frame.sample_rate == TTS_SAMPLE_RATE
        assert frame.num_channels == TTS_NUM_CHANNELS
        assert frame.samples_per_channel == expected_samples

    def test_silence_frame_contains_zeros(self):
        frame = _silence(0.5)

        assert all(b == 0 for b in frame.data)


class TestSessionDataFields:
    def test_pre_combat_agent_type_defaults_to_none(self):
        from session_data import SessionData

        sd = SessionData(player_id="p1", location_id="loc1")
        assert sd.pre_combat_agent_type is None

    def test_pre_combat_agent_type_can_be_set(self):
        from session_data import SessionData

        sd = SessionData(player_id="p1", location_id="loc1")
        sd.pre_combat_agent_type = "wilderness"
        assert sd.pre_combat_agent_type == "wilderness"


class TestExtractPlayerId:
    def _make_ctx(self, metadata: str | None = None) -> MagicMock:
        ctx = MagicMock()
        if metadata is not None:
            ctx.job.metadata = metadata
        else:
            ctx.job = None
        return ctx

    def test_valid_player_id(self):
        ctx = self._make_ctx('{"player_id": "player_abc123"}')
        assert _extract_player_id(ctx) == "player_abc123"

    def test_valid_player_id_with_hyphens(self):
        ctx = self._make_ctx('{"player_id": "player_abc-123"}')
        assert _extract_player_id(ctx) == "player_abc-123"

    def test_rejects_invalid_characters(self):
        ctx = self._make_ctx('{"player_id": "player/../etc"}')
        with patch.dict(os.environ, {"AGENT_ENV": "development"}):
            result = _extract_player_id(ctx)
            assert result == "player_1"

    def test_rejects_too_long_id(self):
        long_id = "a" * 65
        ctx = self._make_ctx(f'{{"player_id": "{long_id}"}}')
        with patch.dict(os.environ, {"AGENT_ENV": "development"}):
            result = _extract_player_id(ctx)
            assert result == "player_1"

    def test_production_raises_on_missing_metadata(self):
        ctx = self._make_ctx(None)
        with patch.dict(os.environ, {"AGENT_ENV": "production"}):
            with pytest.raises(ValueError, match="production"):
                _extract_player_id(ctx)

    def test_production_raises_on_invalid_player_id(self):
        ctx = self._make_ctx('{"player_id": "bad/id"}')
        with patch.dict(os.environ, {"AGENT_ENV": "production"}):
            with pytest.raises(ValueError, match="production"):
                _extract_player_id(ctx)

    def test_dev_fallback_with_no_metadata(self):
        ctx = self._make_ctx(None)
        with patch.dict(os.environ, {"AGENT_ENV": "development"}):
            assert _extract_player_id(ctx) == "player_1"

    def test_dev_fallback_is_default(self):
        ctx = self._make_ctx("{}")
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGENT_ENV", None)
            assert _extract_player_id(ctx) == "player_1"


class TestDMSession:
    @pytest.fixture(autouse=True)
    def _stub_session_hydration(self):
        """The gameplay path calls hydrate_session_state (story-004), which hits the DB. Stub it
        for every test here; the wiring test requests this fixture's mock to assert the call."""
        with patch("session_hydration.hydrate_session_state", new_callable=AsyncMock) as mock_hydrate:
            yield mock_hydrate

    @pytest.mark.asyncio
    async def test_dm_session_creates_session_data(self):
        mock_ctx = MagicMock()
        mock_ctx.room = MagicMock()
        mock_ctx.connect = AsyncMock()
        mock_player = {"name": "Test", "location_id": "accord_guild_hall"}

        with patch("agent.SessionData") as MockSD:
            MockSD.return_value.companion = None
            MockSD.return_value.favor_loss = None
            MockSD.return_value.player_id = "player_1"
            MockSD.return_value.primary_player_id = "player_1"
            with patch("session_startup.AgentSession") as MockSession:
                mock_session_instance = MagicMock()
                mock_session_instance.start = AsyncMock()
                mock_session_instance.generate_reply = MagicMock(side_effect=lambda **_kwargs: completed_handle())
                MockSession.return_value = mock_session_instance

                with patch("session_startup.deepgram.STT"):
                    with patch("session_startup.create_gameplay_llm"):
                        with patch("session_startup._make_tts"):
                            with patch("session_startup.inference.VAD"):
                                with patch("session_startup.inference.TurnDetector"):
                                    with patch(
                                        "agent.db_queries.get_player", new_callable=AsyncMock, return_value=mock_player
                                    ):
                                        with patch(
                                            "db_quest_queries.get_last_session_summary",
                                            new_callable=AsyncMock,
                                            return_value=None,
                                        ):
                                            with patch(
                                                "db_quest_queries.get_player_flag",
                                                new_callable=AsyncMock,
                                                return_value=False,
                                            ):
                                                with patch(
                                                    "agent.db_content_queries.get_location",
                                                    new_callable=AsyncMock,
                                                    return_value={"region_type": "city", "corruption_level": 0},
                                                ):
                                                    from agent import dm_session

                                                    await dm_session(mock_ctx)

                MockSD.assert_called_once_with(
                    player_id="player_1",
                    session_id="isolated-session",
                    versions=SessionVersions(),
                    location_id="accord_guild_hall",
                    room=mock_ctx.room,
                    patron_id="none",
                )

    @pytest.mark.asyncio
    async def test_dm_session_connects_room_before_starting_session(self):
        """RoomOptions names the primary player, so RoomIO reads room.local_participant while
        AgentSession.start sets up. LiveKit auto-connects only after that, so dm_session must
        connect first or every real voice session crashes before the DM speaks."""
        calls: list[str] = []
        mock_ctx = MagicMock()
        mock_ctx.room = MagicMock()
        mock_ctx.connect = AsyncMock(side_effect=lambda *_a, **_k: calls.append("connect"))
        mock_player = {"name": "Test", "location_id": "accord_guild_hall"}

        with contextlib.ExitStack() as stack:
            MockSD = stack.enter_context(patch("agent.SessionData"))
            MockSD.return_value.companion = None
            MockSD.return_value.favor_loss = None
            MockSD.return_value.player_id = "player_1"
            MockSD.return_value.primary_player_id = "player_1"
            MockSession = stack.enter_context(patch("session_startup.AgentSession"))
            MockSession.return_value.start = AsyncMock(side_effect=lambda *_a, **_k: calls.append("start"))
            MockSession.return_value.generate_reply = MagicMock(side_effect=lambda **_kwargs: completed_handle())
            for target in (
                "session_startup.deepgram.STT",
                "session_startup.create_gameplay_llm",
                "session_startup._make_tts",
                "session_startup.inference.VAD",
                "session_startup.inference.TurnDetector",
            ):
                stack.enter_context(patch(target))
            for target, value in (
                ("agent.db_queries.get_player", mock_player),
                ("db_quest_queries.get_last_session_summary", None),
                ("db_quest_queries.get_player_flag", False),
                ("agent.db_content_queries.get_location", {"region_type": "city", "corruption_level": 0}),
            ):
                stack.enter_context(patch(target, new_callable=AsyncMock, return_value=value))
            from agent import dm_session

            await dm_session(mock_ctx)

        assert calls[:2] == ["connect", "start"]

    @pytest.mark.asyncio
    async def test_dm_session_hydrates_session_state_once_for_returning_player(self, _stub_session_hydration):
        mock_hydrate = _stub_session_hydration
        mock_ctx = MagicMock()
        mock_ctx.room = MagicMock()
        mock_ctx.connect = AsyncMock()
        mock_player = {"name": "Test", "location_id": "accord_guild_hall"}

        with patch("agent.SessionData") as MockSD:
            MockSD.return_value.companion = None
            MockSD.return_value.favor_loss = None
            with patch("session_startup.AgentSession") as MockSession:
                mock_session_instance = MagicMock()
                mock_session_instance.start = AsyncMock()
                mock_session_instance.generate_reply = MagicMock(side_effect=lambda **_kwargs: completed_handle())
                MockSession.return_value = mock_session_instance

                with patch("session_startup.deepgram.STT"):
                    with patch("session_startup.create_gameplay_llm"):
                        with patch("session_startup._make_tts"):
                            with patch("session_startup.inference.VAD"):
                                with patch("session_startup.inference.TurnDetector"):
                                    with patch(
                                        "agent.db_queries.get_player",
                                        new_callable=AsyncMock,
                                        return_value=mock_player,
                                    ):
                                        with patch(
                                            "db_quest_queries.get_last_session_summary",
                                            new_callable=AsyncMock,
                                            return_value=None,
                                        ):
                                            with patch(
                                                "db_quest_queries.get_player_flag",
                                                new_callable=AsyncMock,
                                                return_value=False,
                                            ):
                                                with patch(
                                                    "agent.db_content_queries.get_location",
                                                    new_callable=AsyncMock,
                                                    return_value={"region_type": "city", "corruption_level": 0},
                                                ):
                                                    from agent import dm_session

                                                    await dm_session(mock_ctx)

                                                    mock_hydrate.assert_awaited_once_with(
                                                        MockSD.return_value, mock_player
                                                    )

    @pytest.mark.asyncio
    async def test_dm_session_starts_agent_session_with_city_agent(self):
        mock_ctx = MagicMock()
        mock_ctx.room = MagicMock()
        mock_ctx.connect = AsyncMock()
        mock_player = {"name": "Test", "location_id": "accord_guild_hall"}

        with patch("agent.SessionData") as MockSD:
            MockSD.return_value.companion = None
            MockSD.return_value.favor_loss = None
            MockSD.return_value.player_id = "player_1"
            MockSD.return_value.primary_player_id = "player_1"
            with patch("session_startup.AgentSession") as MockSession:
                mock_session_instance = MagicMock()
                mock_session_instance.start = AsyncMock()
                mock_session_instance.generate_reply = MagicMock(side_effect=lambda **_kwargs: completed_handle())
                MockSession.return_value = mock_session_instance

                with patch("session_startup.deepgram.STT"):
                    with patch("session_startup.create_gameplay_llm"):
                        with patch("session_startup._make_tts"):
                            with patch("session_startup.inference.VAD"):
                                with patch("session_startup.inference.TurnDetector"):
                                    with patch(
                                        "agent.db_queries.get_player", new_callable=AsyncMock, return_value=mock_player
                                    ):
                                        with patch(
                                            "db_quest_queries.get_last_session_summary",
                                            new_callable=AsyncMock,
                                            return_value=None,
                                        ):
                                            with patch(
                                                "db_quest_queries.get_player_flag",
                                                new_callable=AsyncMock,
                                                return_value=False,
                                            ):
                                                with patch(
                                                    "agent.db_content_queries.get_location",
                                                    new_callable=AsyncMock,
                                                    return_value={"region_type": "city", "corruption_level": 0},
                                                ):
                                                    from agent import dm_session

                                                    await dm_session(mock_ctx)

                mock_session_instance.start.assert_awaited_once()
                start_call = mock_session_instance.start.call_args
                assert start_call[1]["room"] == mock_ctx.room
                assert isinstance(start_call[1]["agent"], ExplorationAgent)
                assert start_call[1]["agent"]._agent_type == "city"
                room_options = start_call[1]["room_options"]
                assert room_options.participant_identity == "player_1"
                assert room_options.close_on_disconnect is False
                assert room_options.audio_input is False
                assert room_options.text_input is False
                assert room_options.get_audio_input_options() is None
                assert room_options.get_text_input_options() is None

    @pytest.mark.asyncio
    async def test_dm_session_generates_initial_greeting(self):
        mock_ctx = MagicMock()
        mock_ctx.room = MagicMock()
        mock_ctx.connect = AsyncMock()
        mock_player = {"name": "Test", "location_id": "accord_guild_hall"}

        with patch("agent.SessionData") as MockSD:
            MockSD.return_value.companion = None
            MockSD.return_value.favor_loss = None
            with patch("session_startup.AgentSession") as MockSession:
                mock_session_instance = MagicMock()
                mock_session_instance.start = AsyncMock()
                mock_session_instance.generate_reply = MagicMock(side_effect=lambda **_kwargs: completed_handle())
                MockSession.return_value = mock_session_instance

                with patch("session_startup.deepgram.STT"):
                    with patch("session_startup.create_gameplay_llm"):
                        with patch("session_startup._make_tts"):
                            with patch("session_startup.inference.VAD"):
                                with patch("session_startup.inference.TurnDetector"):
                                    with patch(
                                        "agent.db_queries.get_player", new_callable=AsyncMock, return_value=mock_player
                                    ):
                                        with patch(
                                            "db_quest_queries.get_last_session_summary",
                                            new_callable=AsyncMock,
                                            return_value=None,
                                        ):
                                            with patch(
                                                "db_quest_queries.get_player_flag",
                                                new_callable=AsyncMock,
                                                return_value=False,
                                            ):
                                                with patch(
                                                    "agent.db_content_queries.get_location",
                                                    new_callable=AsyncMock,
                                                    return_value={"region_type": "city", "corruption_level": 0},
                                                ):
                                                    from agent import dm_session

                                                    await dm_session(mock_ctx)

                mock_session_instance.generate_reply.assert_called_once()
                call_kwargs = mock_session_instance.generate_reply.call_args[1]
                instructions = call_kwargs["instructions"]
                assert "enter_location" in instructions
                assert "accord_guild_hall" in instructions
