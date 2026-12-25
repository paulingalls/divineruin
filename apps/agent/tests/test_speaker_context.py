import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from livekit.agents import AgentSession, llm
from livekit.agents.voice.events import CloseEvent, CloseReason
from session_outcome_fixture import isolated_outcome_completion as isolated_outcome_completion
from session_summary_fixture import recap
from test_background_process import _mock_db_for_warm_layer

import event_types as E
import session_outcome
from background_process import BackgroundProcess
from bg_speech import PendingSpeech, SpeechPriority
from caster_state import ConcentrationState, ResonanceTrack
from combat_agent import CombatAgent
from exit_policy import GateFacts
from exploration_agent import ExplorationAgent
from hollowed_hallucinations import HallucinationSelections
from npc_presence import NPCPresence
from party_state import PartyMember
from session_data import SessionData
from session_tools import end_session
from speaker_context import build_speaker_context
from warm_layer import gather_warm_layer


def party_session() -> SessionData:
    sd = SessionData(player_id="host", location_id="hall")
    sd.party.members.append(
        PartyMember(player_id="guest", resonance=ResonanceTrack(), concentration=ConcentrationState())
    )
    owner = MagicMock()
    owner.lifecycle.is_live.return_value = True
    sd.multiplayer_owner = owner
    sd.cached_npc_names = ["Barkeep"]
    return sd


@pytest.mark.asyncio
async def test_hot_context_tracks_authenticated_speaker_on_each_turn():
    sd = party_session()
    agent = ExplorationAgent()
    players = {
        "host": {"name": "Ada", "hp": {"current": 9, "max": 10}},
        "guest": {"name": "Bryn", "hp": {"current": 4, "max": 12}, "temp_hp": 9},
    }
    quests = {
        "host": [
            {
                "quest_id": "host",
                "quest_name": "Host Quest",
                "type": "main",
                "updated_at": None,
                "current_stage": 0,
                "stages": [{"objective": "Find host map"}],
            }
        ],
        "guest": [
            {
                "quest_id": "guest",
                "quest_name": "Guest Quest",
                "type": "main",
                "updated_at": None,
                "current_stage": 0,
                "stages": [{"objective": "Find guest key"}],
            }
        ],
    }
    activities = {"host": [{"activity_type": "crafting"}], "guest": [{"activity_type": "companion_errand"}]}

    async def get_player(pid):
        return players[pid]

    async def get_quests(pid):
        return quests[pid]

    async def get_activities(pid, status):
        if status == "resolved":
            return []
        assert status == "in_progress"
        return activities[pid]

    background = BackgroundProcess(MagicMock(), sd)
    with (
        patch.object(ExplorationAgent, "session", property(lambda _: MagicMock(userdata=sd))),
        patch("db_queries.get_player", side_effect=get_player),
        patch("db_quest_queries.get_player_quest_decisions", new_callable=AsyncMock, return_value={}),
        patch("db_queries.get_unstarted_quests_by_giver", new_callable=AsyncMock, return_value=[]),
        patch("scene_state.open_scene_ids", new_callable=AsyncMock, return_value=()),
        patch("db_quest_queries.get_active_player_quests", side_effect=get_quests),
        patch("db_activity_queries.get_player_activities", side_effect=get_activities),
        patch(
            "db_training.get_player_active_training_activities",
            new_callable=AsyncMock,
            return_value=[],
        ),
        patch("db_content_queries.get_location", new_callable=AsyncMock, return_value=None),
        patch(
            "db_queries.get_npc_presence",
            new_callable=AsyncMock,
            return_value=NPCPresence([], [{"name": "Barkeep"}], {}),
        ),
        patch("warm_prompts.build_warm_layer", new_callable=MagicMock, return_value="host warm"),
        patch.object(background, "_apply_warm", new_callable=AsyncMock),
    ):
        await background._rebuild_warm_layer()
        contexts = []
        for pid in ("guest", "host", "guest"):
            if len(contexts) == 2:
                players["guest"]["hp"]["current"] = 3
                players["guest"]["temp_hp"] = 0
                quests["guest"][0]["stages"][0]["objective"] = "Open guest door"
                activities["guest"] = [{"activity_type": "crafting"}]
                await background._rebuild_warm_layer()
            with sd._bind_authenticated_actor(pid, 1, lambda *_: None):
                ctx = llm.ChatContext()
                await agent.on_user_turn_completed(ctx, MagicMock())
                contexts.append(" ".join(str(m.content) for m in ctx.items if isinstance(m, llm.ChatMessage)))

    assert "Speaker: Bryn (player guest); HP 4/12 +9 temp;" in contexts[0]
    assert "Find guest key" in contexts[0] and "companion_errand" in contexts[0]
    assert "Ada" not in contexts[0] and "Host Quest" not in contexts[0]
    assert "[NPCs nearby: Barkeep]" in contexts[0]
    assert "Speaker: Ada (player host); HP 9/10;" in contexts[1]
    assert "Find host map" in contexts[1] and "crafting" in contexts[1]
    assert "Bryn" not in contexts[1] and "Guest Quest" not in contexts[1]
    assert "HP 3/12;" in contexts[2] and "Open guest door" in contexts[2]
    assert "Find guest key" not in contexts[2]


def test_speaker_snapshot_handles_training_and_explicit_absence():
    player = {"name": "Bryn", "hp": {"current": 4, "max": 12}}
    training = [{"activity_type": "technique_base", "data": {"program_name": "Sword Drills"}}]
    assert "activity: Sword Drills" in build_speaker_context("guest", player, [], [], training).render()
    empty = build_speaker_context("guest", player, [], [], []).render()
    assert "quest step: none" in empty and "activity: none" in empty
    follower = {**player, "divine_favor": {"patron": "kaelen", "level": 0, "max": 100}}
    assert "HP 4/17;" in build_speaker_context("guest", follower, [], [], []).render()


def test_speaker_quest_choice_is_stable_across_db_row_order():
    player = {"name": "Bryn", "hp": {"current": 4, "max": 12}}
    quests = [
        {"quest_id": "z", "quest_name": "Later", "current_stage": 0, "stages": [{"objective": "Last"}]},
        {"quest_id": "a", "quest_name": "First", "current_stage": 0, "stages": [{"objective": "First step"}]},
    ]
    first = build_speaker_context("guest", player, quests, [], []).render()
    assert first == build_speaker_context("guest", player, list(reversed(quests)), [], []).render()
    assert "First step" in first and "Last" not in first


@pytest.mark.asyncio
async def test_background_refresh_keeps_last_good_speaker_on_missing_row_and_io_error(caplog):
    sd = party_session()
    background = BackgroundProcess(MagicMock(), sd)
    guest = {"name": "Bryn", "hp": {"current": 4, "max": 12}}
    rows: dict[str, dict | Exception | None] = {
        "host": {"name": "Ada", "hp": {"current": 9, "max": 10}},
        "guest": guest,
    }

    async def get_player(pid):
        value = rows[pid]
        if isinstance(value, Exception):
            raise value
        return value

    with (
        patch("db_queries.get_player", side_effect=get_player),
        patch("db_activity_queries.get_player_activities", new_callable=AsyncMock, return_value=[]),
        patch("db_quest_queries.get_player_quest_decisions", new_callable=AsyncMock, return_value={}),
        patch("db_queries.get_unstarted_quests_by_giver", new_callable=AsyncMock, return_value=[]),
        patch("scene_state.open_scene_ids", new_callable=AsyncMock, return_value=()),
        patch("db_quest_queries.get_active_player_quests", new_callable=AsyncMock, return_value=[]),
        patch(
            "db_training.get_player_active_training_activities",
            new_callable=AsyncMock,
            return_value=[],
        ),
        patch("db_content_queries.get_location", new_callable=AsyncMock, return_value=None),
        patch("db_queries.get_npc_presence", new_callable=AsyncMock, return_value=NPCPresence([], [], {})),
        patch("warm_prompts.build_warm_layer", new_callable=MagicMock, return_value="host warm"),
        patch.object(background, "_apply_warm", new_callable=AsyncMock),
    ):
        rows["guest"] = None
        await background.refresh_companion_context()
        with sd._bind_authenticated_actor("guest", 1, lambda *_: None):
            from speaker_context import speaker_line

            assert speaker_line(sd) == "[Speaker: player guest]"
        rows["guest"] = guest
        await background.refresh_companion_context()
        with sd._bind_authenticated_actor("guest", 1, lambda *_: None):
            assert "Bryn" in speaker_line(sd)
        rows["host"] = {"name": "Ada", "hp": {"current": 7, "max": 10}}
        rows["guest"] = OSError("offline")
        await background.refresh_companion_context()
        with sd._bind_authenticated_actor("guest", 1, lambda *_: None):
            assert "Bryn" in speaker_line(sd)
        with sd._bind_authenticated_actor("host", 1, lambda *_: None):
            assert "HP 7/10" in speaker_line(sd)
        rows["guest"] = {"name": "broken"}
        with pytest.raises(KeyError, match="hp"):
            await background.refresh_companion_context()
    assert "Speaker player guest is missing" in caplog.text
    assert "Speaker refresh failed for guest" in caplog.text


@pytest.mark.asyncio
async def test_turn_hooks_use_cache_without_database_and_name_missing_speaker():
    sd = party_session()
    exploration = ExplorationAgent()
    combat = CombatAgent()
    with (
        patch.object(ExplorationAgent, "session", property(lambda _: MagicMock(userdata=sd))),
        patch.object(CombatAgent, "session", property(lambda _: MagicMock(userdata=sd))),
        patch("db.get_pool", side_effect=AssertionError("hot path queried DB")),
    ):
        with sd._bind_authenticated_actor("guest", 1, lambda *_: None):
            for agent in (exploration, combat):
                ctx = llm.ChatContext()
                await agent.on_user_turn_completed(ctx, MagicMock())
                assert "[Speaker: player guest]" in " ".join(
                    str(item.content) for item in ctx.items if isinstance(item, llm.ChatMessage)
                )


@pytest.mark.asyncio
async def test_session_init_uses_host_during_guest_handback():
    sd = party_session()
    query = AsyncMock(return_value={"player_id": "host"})
    publish = AsyncMock()
    with (
        patch("exploration_agent.db_session_queries.get_session_init_payload", query),
        patch("exploration_agent.publish_game_event", publish),
    ):
        with sd._bind_authenticated_actor("guest", 1, lambda *_: None):
            task = asyncio.create_task(ExplorationAgent()._publish_session_init(sd))
            await task
    query.assert_awaited_once_with("host", present_member_ids=("host", "guest"))
    assert publish.await_args is not None
    assert publish.await_args.args[1] == E.SESSION_INIT


@pytest.mark.asyncio
async def test_session_end_recap_survives_host_close_task():
    sd = party_session()
    sd.room = MagicMock()
    sd.room.isconnected.return_value = True
    sd.room.local_participant.publish_data = AsyncMock()
    session = AgentSession(max_tool_steps=5, userdata=sd)
    sd.background = BackgroundProcess(session, sd)
    session_outcome.watch_close(session, sd)
    summary = recap("Party returned")
    with (
        patch("session_end.generate_session_summary", new_callable=AsyncMock, return_value=summary),
        patch("session_end.db_mutations.save_session_summary", new_callable=AsyncMock) as save,
    ):
        with sd._bind_authenticated_actor("host", 1, lambda *_: None):
            await end_session._func(MagicMock(userdata=sd), "goodbye")
            session.emit("close", CloseEvent(reason=CloseReason.JOB_SHUTDOWN))
            assert sd.session_end_task is not None
            await sd.session_end_task
    save.assert_awaited_once_with("host", sd.session_id, summary, versions=sd.versions)
    assert len([e for e in sd.event_bus.drain() if e.event_type == E.SESSION_END]) == 1


@pytest.mark.asyncio
async def test_warm_facts_belong_to_host_during_guest_turn():
    sd = party_session()
    sd.companion = MagicMock(
        name="Kael",
        is_present=True,
        is_conscious=True,
        emotional_state="steady",
        session_count=0,
        affinity=0,
        session_memories=[],
    )
    sd.companion.name = "Kael"
    location = {
        "id": "hall",
        "region": "fixture_isle",
        "name": "Hall",
        "region_type": "city",
        "exits": {
            "north": {
                "destination": "gate",
                "requires": {"player_flag": "host_flag"},
                "blocked_hint": "The gate holds.",
                "open_hint": "The gate opens.",
            }
        },
    }
    quests = [
        {
            "quest_id": "host",
            "quest_name": "Host Quest",
            "type": "main",
            "updated_at": None,
            "current_stage": 0,
            "stages": [
                {
                    "objective": "Find host map",
                    "completion_conditions": {"type": "item_discovered", "items": ["host_map"], "location": "hall"},
                }
            ],
        }
    ]
    npc = [{"id": "keeper", "name": "Keeper", "role": "guide", "default_disposition": "neutral"}]
    with (
        _mock_db_for_warm_layer(location=location, npcs=npc),
        patch(
            "db_quest_queries.get_active_player_quests",
            side_effect=lambda pid: quests if pid == "host" else [],
        ),
        patch("db_queries.get_settlement_market", return_value=[]),
        patch("db_relationship_queries.get_npc_dispositions", return_value={"keeper": "friendly"}) as dispositions,
        patch("db_content_queries.get_all_locations", return_value={}),
        patch("db_exit_queries.load_exit_facts", return_value=GateFacts()) as exit_check,
    ):
        with sd._bind_authenticated_actor("guest", 1, lambda *_: None):
            result = await gather_warm_layer(sd, sd.primary_player_id, object(), HallucinationSelections())
    assert result is not None
    warm = result.text
    arguments = dispositions.await_args
    assert arguments is not None
    assert arguments.args[1] == "host"
    exit_check.assert_awaited_once_with(("host", "guest"), [{"player_flag": "host_flag"}])
    assert "AFFORDANCES — host player host" in warm
    assert "Find host map" in warm
    assert "friendly" in warm and "north (locked: The gate holds.)" in warm
    assert "SESSION COMPANION — Kael (host player host)" in warm
    assert "guest" not in warm


@pytest.mark.asyncio
async def test_background_rebuild_reads_host_under_guest_binding():
    sd = party_session()
    session = MagicMock()
    background = BackgroundProcess(session, sd)
    quests = AsyncMock(return_value=[])
    training = AsyncMock(return_value=[])
    with (
        patch("db_quest_queries.get_player_quest_decisions", new_callable=AsyncMock, return_value={}),
        patch("db_queries.get_unstarted_quests_by_giver", new_callable=AsyncMock, return_value=[]),
        patch("scene_state.open_scene_ids", new_callable=AsyncMock, return_value=()),
        patch("db_quest_queries.get_active_player_quests", quests),
        patch("db_training.get_player_active_training_activities", training),
        patch(
            "db_queries.get_player",
            new_callable=AsyncMock,
            return_value={"name": "Name", "hp": {"current": 1, "max": 1}},
        ),
        patch("db_activity_queries.get_player_activities", new_callable=AsyncMock, return_value=[]),
        patch("db_content_queries.get_location", new_callable=AsyncMock, return_value=None),
        patch(
            "db_queries.get_npc_presence",
            new_callable=AsyncMock,
            return_value=NPCPresence([], [], {}),
        ),
        patch("warm_prompts.build_warm_layer", new_callable=MagicMock, return_value="host warm") as build,
        patch.object(background, "_apply_warm", new_callable=AsyncMock),
    ):
        with sd._bind_authenticated_actor("guest", 1, lambda *_: None):
            task = asyncio.create_task(background._rebuild_warm_layer())
            await task
    assert [call.args[0] for call in quests.await_args_list] == ["host", "guest"]
    assert [call.args[0] for call in training.await_args_list] == ["host", "guest"]
    assert set(sd.speaker_summaries) == {"host", "guest"}
    assert build.call_args is not None
    assert build.call_args.args[1] == "host"


@pytest.mark.asyncio
async def test_favor_whisper_mark_uses_host_during_guest_turn():
    sd = party_session()
    background = BackgroundProcess(MagicMock(), sd)
    background._speech_queue.append(
        PendingSpeech(
            priority=SpeechPriority.IMPORTANT, instructions="A whisper", stinger_sound="divine", recipient_id="host"
        )
    )
    with (
        patch("background_process.publish_companion_cue", new_callable=AsyncMock),
        patch("game_events.publish_game_event", new_callable=AsyncMock),
        patch("background_process.asyncio.sleep", new_callable=AsyncMock),
        patch("bg_whisper_delivery.db_queries.get_player", new=AsyncMock(return_value={"name": "Host"})),
        patch("background_process.deliver_speech", new_callable=AsyncMock, return_value=True),
        patch("db_activity_queries.get_divine_favor", new_callable=AsyncMock, return_value={"level": 2}) as favor,
        patch("bg_whisper_delivery.db_mutations_divine.mark_favor_whisper_level", new_callable=AsyncMock) as mark,
    ):
        with sd._bind_authenticated_actor("guest", 1, lambda *_: None):
            await background._deliver_speech()
    favor.assert_awaited_once_with("host")
    mark.assert_awaited_once_with("host", 2)
