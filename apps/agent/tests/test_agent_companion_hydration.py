from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from session_outcome_fixture import isolated_outcome_startup as isolated_outcome_startup
from speech_handles import completed_handle

from companion_profiles import get_companion_profile
from exploration_agent import ExplorationAgent
from session_data import CompanionState, SessionData
from system_prompts import build_system_prompt


def _fake_hydrated_companion(
    _player_id: str, companion_id: str, name: str, *, player_level: int = 1, conn=None
) -> CompanionState:
    return CompanionState(id=companion_id, name=name, player_level=player_level, session_count=1)


async def _start_gameplay(room, session, agent, _userdata):
    await session.start(room=room, agent=agent)


async def _run_dm_session(player: dict) -> tuple[MagicMock, AsyncMock, SessionData]:
    from agent import dm_session

    ctx = MagicMock()
    ctx.job = None
    ctx.room = MagicMock()
    ctx.connect = AsyncMock()
    session = MagicMock()
    session.start = AsyncMock()
    session.generate_reply = MagicMock(side_effect=lambda **_kwargs: completed_handle())

    with (
        patch("session_startup.AgentSession", return_value=session) as session_factory,
        patch("session_startup.deepgram.STT"),
        patch("session_startup.create_gameplay_llm"),
        patch("session_startup._make_tts"),
        patch("session_startup.inference.VAD"),
        patch("session_startup.inference.TurnDetector"),
        patch("agent.db_queries.get_player", new_callable=AsyncMock, return_value=player),
        patch("db_quest_queries.get_last_session_summary", new_callable=AsyncMock, return_value=None),
        patch(
            "agent.db_content_queries.get_location",
            new_callable=AsyncMock,
            return_value={"region_type": "city", "corruption_level": 0},
        ),
        patch("session_hydration.admit_player_places", return_value=(player, "")),
        patch("session_hydration.hydrate_session_state", new_callable=AsyncMock),
        patch("agent._setup_reconnection"),
        patch("agent.start_gameplay_session", new=_start_gameplay),
        patch(
            "companion_relationship_queries.hydrate_companion_state",
            new_callable=AsyncMock,
            side_effect=_fake_hydrated_companion,
        ) as hydrate,
    ):
        await dm_session(ctx)

    userdata = session_factory.call_args.kwargs["userdata"]
    return session, hydrate, userdata


class TestReturningPlayerCompanion:
    @pytest.mark.asyncio
    async def test_session_start_hydrates_the_stamped_companion(self):
        player = {
            "name": "Aric",
            "class": "mage",
            "companion": {"assigned_id": "fixture_kite"},
            "level": 19,
            "location_id": "accord_guild_hall",
            "flags": {"onboarding_beat": "complete", "companion_met": True},
        }

        _session, hydrate, userdata = await _run_dm_session(player)

        hydrate.assert_awaited_once_with("player_1", "fixture_kite", "Kite", player_level=19, conn=None)
        companion = userdata.companion
        assert companion is not None
        assert companion.id == "fixture_kite"
        assert companion.name == "Kite"
        assert companion.player_level == 19
        assert companion.session_count == 1
        assert companion.last_speech_time > 0

    @pytest.mark.asyncio
    async def test_invalid_stamp_fails_loud_at_returning_companion_hydration(self):
        player = {
            "name": "Aric",
            "class": "warrior",
            "companion": {"assigned_id": ""},
            "level": 1,
            "location_id": "accord_guild_hall",
            "flags": {"onboarding_beat": "complete", "companion_met": True},
        }

        with pytest.raises(ValueError, match="no valid assigned companion stamp"):
            await _run_dm_session(player)

    @pytest.mark.asyncio
    async def test_completed_onboarding_dispatches_city_agent(self):
        player = {
            "name": "Aric",
            "class": "warrior",
            "companion": {"assigned_id": "fixture_rook"},
            "level": 1,
            "location_id": "accord_guild_hall",
            "flags": {"onboarding_beat": "complete", "companion_met": True},
        }

        session, _hydrate, _userdata = await _run_dm_session(player)

        gameplay_agent = session.start.call_args.kwargs["agent"]
        assert isinstance(gameplay_agent, ExplorationAgent)
        assert gameplay_agent._agent_type == "city"


class TestCompanionPrompt:
    def test_verbal_companion_section_uses_assigned_profile(self):
        profile = get_companion_profile("fixture_rook")

        prompt = build_system_prompt(
            "accord_guild_hall",
            CompanionState(id=profile.id, name=profile.name),
        )

        assert "## Companion — Rook" in prompt
        assert f"[{profile.voice_id}, emotion]" in prompt
        # Constraint 6: begin_activity(kind="companion_errand") refuses any id but the assigned
        # one, and the prompt is the only channel that can produce it — the DM sees the name and
        # the voice tag everywhere else, never the tool id.
        assert f"Tool id: {profile.id}" in prompt
        assert "fixture_kite" not in prompt
        assert profile.speech_style in prompt
        assert all(trait in prompt for trait in profile.personality)
        assert all(mannerism in prompt for mannerism in profile.mannerisms)
        assert "## Companion — Kite" not in prompt
        # Cost model: the section rides the CACHED static layer, so it must not vary with the
        # per-turn mutable half of CompanionState. Reds the moment affinity/session_count/mood
        # is interpolated into it.
        assert prompt == build_system_prompt(
            "accord_guild_hall",
            CompanionState(
                id=profile.id,
                name=profile.name,
                session_count=9,
                affinity=40,
                emotional_state="alert",
                session_memories=["fought a Hollow rider"],
                last_speech_time=1234.5,
            ),
        )

    def test_non_verbal_companion_is_profiled_without_dialogue_instruction(self):
        profile = get_companion_profile("fixture_kite")

        prompt = build_system_prompt(
            "accord_guild_hall",
            CompanionState(id=profile.id, name=profile.name),
        )

        assert "## Companion — Kite" in prompt
        assert profile.voice_id in prompt
        assert f"Tool id: {profile.id}" in prompt
        assert profile.speech_style in prompt
        assert all(trait in prompt for trait in profile.personality)
        assert all(mannerism in prompt for mannerism in profile.mannerisms)
        assert f"[{profile.voice_id}," not in prompt
        assert f"{profile.name} is non-verbal" in prompt
        assert "Never use it as a dialogue tag" in prompt
