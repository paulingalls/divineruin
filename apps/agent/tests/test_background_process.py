import time
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from speech_handles import completed_handle

import event_types as E
from background_process import BackgroundProcess
from bg_speech import PendingSpeech, SpeechPriority
from event_bus import GameEvent
from exit_policy import GateFacts
from npc_presence import NPCPresence
from session_data import CombatParticipant, CombatState, CompanionState, SessionData


@contextmanager
def _mock_db_for_warm_layer(quests=None, location=None, npcs=None, training=None):
    """Mock the DB calls used by _rebuild_warm_layer."""
    with (
        patch("scene_state.open_scene_ids", new_callable=AsyncMock, return_value=()),
        patch("db_quest_queries.get_player_quest_decisions", new_callable=AsyncMock, return_value={}),
        patch("db_queries.get_unstarted_quests_by_giver", new_callable=AsyncMock, return_value=[]),
        patch("db_queries.get_player", new_callable=AsyncMock, return_value=None),
        patch("db_activity_queries.get_player_activities", new_callable=AsyncMock, return_value=[]),
        patch("db_quest_queries.get_active_player_quests", new_callable=AsyncMock, return_value=quests or []),
        patch("db_content_queries.get_location", new_callable=AsyncMock, return_value=location),
        patch(
            "db_queries.get_npc_presence",
            new_callable=AsyncMock,
            return_value=NPCPresence([], npcs or [], {}),
        ),
        patch(
            "db_training.get_player_active_training_activities",
            new_callable=AsyncMock,
            return_value=training or [],
        ),
    ):
        yield


def _make_session_data(**kwargs: object) -> SessionData:
    sd = SessionData(player_id="player_1", location_id="accord_guild_hall")
    for key, value in kwargs.items():
        setattr(sd, key, value)
    return sd


def _make_bg(session_data=None) -> tuple[BackgroundProcess, MagicMock, MagicMock]:
    sd = session_data or _make_session_data()
    agent = MagicMock()
    agent.update_instructions = AsyncMock()
    # The process composes the CURRENT agent's static half, so a mock target must answer with
    # a real string (a MagicMock would not join).
    agent.static_prompt = MagicMock(return_value="STATIC")
    session = MagicMock()
    session.current_agent = agent
    session.generate_reply = MagicMock(side_effect=lambda **_kwargs: completed_handle())
    bg = BackgroundProcess(session=session, session_data=sd)
    return bg, agent, session


class TestHandleEvents:
    def test_location_changed_triggers_rebuild(self):
        bg, _, _ = _make_bg()
        events = [GameEvent(event_type=E.LOCATION_CHANGED, payload={"new_location": "market"})]
        assert bg._handle_events(events) is True

    def test_quest_updated_triggers_rebuild(self):
        bg, _, _ = _make_bg()
        events = [GameEvent(event_type=E.QUEST_UPDATED, payload={"quest_name": "Test"})]
        assert bg._handle_events(events) is True

    def test_disposition_changed_triggers_rebuild(self):
        bg, _, _ = _make_bg()
        events = [GameEvent(event_type=E.DISPOSITION_CHANGED, payload={})]
        assert bg._handle_events(events) is True

    def test_unrelated_event_no_rebuild(self):
        bg, _, _ = _make_bg()
        events = [GameEvent(event_type=E.DICE_ROLL, payload={})]
        assert bg._handle_events(events) is False

    def test_location_changed_queues_speech(self):
        bg, _, _ = _make_bg()
        events = [GameEvent(event_type=E.LOCATION_CHANGED, payload={"new_location": "market"})]
        bg._handle_events(events)
        assert len(bg._speech_queue) == 1
        assert bg._speech_queue[0].priority == SpeechPriority.IMPORTANT

    def test_quest_updated_queues_speech(self):
        bg, _, _ = _make_bg()
        events = [GameEvent(event_type=E.QUEST_UPDATED, payload={"quest_name": "Anomaly", "objective": "Find source"})]
        bg._handle_events(events)
        assert len(bg._speech_queue) == 1
        assert "Anomaly" in bg._speech_queue[0].instructions

    def test_batch_events(self):
        bg, _, _ = _make_bg()
        events = [
            GameEvent(event_type=E.LOCATION_CHANGED, payload={"new_location": "a"}),
            GameEvent(event_type=E.QUEST_UPDATED, payload={"quest_name": "B", "objective": "C"}),
            GameEvent(event_type=E.DICE_ROLL, payload={}),
        ]
        assert bg._handle_events(events) is True
        assert len(bg._speech_queue) == 2


QUEST_WITH_BEATS = {
    "quest_id": "greyvale_anomaly",
    "quest_name": "The Greyvale Anomaly",
    "current_stage": 0,
    "stages": [{"id": "s0", "objective": "Travel."}],
    "scene_graph": [{"scene_id": "scene_road", "stage_refs": [0]}],
}

SCENE_CACHE_FOR_BEATS = {
    "scene_road": {
        "id": "scene_road",
        "name": "Road to Millhaven",
        "type": "quest",
        "region_type": "wilderness",
        "instructions": "Travel narration.",
        "beats": [
            {
                "id": "beat_1",
                "description": "Depart.",
                "completion_condition": "Player travels north",
                "companion_hints": ["Hint A1", "Hint A2"],
                "hint_delay_seconds": 45,
            },
            {
                "id": "beat_2",
                "description": "Unease.",
                "completion_condition": "Player notices quiet",
                "companion_hints": ["Hint B1"],
                "hint_delay_seconds": 60,
            },
        ],
    },
}

QUEST_NO_SCENES = {
    "quest_id": "plain",
    "quest_name": "Plain",
    "current_stage": 0,
    "stages": [{"id": "s0", "objective": "Do stuff."}],
}


class TestCheckSceneBeatHints:
    def test_no_hint_during_combat(self):
        cs = CombatState(
            combat_id="test",
            participants=[
                CombatParticipant(id="p1", name="P", type="player", initiative=10, hp_current=10, hp_max=10, ac=10)
            ],
            initiative_order=["p1"],
        )
        sd = _make_session_data(combat_state=cs, last_player_speech_time=time.time() - 60)
        bg, _, _ = _make_bg(session_data=sd)
        bg._quest_cache = [QUEST_WITH_BEATS]
        bg._scene_cache = SCENE_CACHE_FOR_BEATS
        bg._check_scene_beat_hints()
        assert len(bg._speech_queue) == 0

    def test_no_hint_if_no_speech_time(self):
        sd = _make_session_data(last_player_speech_time=0.0)
        bg, _, _ = _make_bg(session_data=sd)
        bg._quest_cache = [QUEST_WITH_BEATS]
        bg._scene_cache = SCENE_CACHE_FOR_BEATS
        bg._check_scene_beat_hints()
        assert len(bg._speech_queue) == 0

    def _make_sd_with_companion(self, **kwargs):
        defaults = {"last_player_speech_time": time.time() - 50}
        defaults.update(kwargs)
        sd = _make_session_data(**defaults)
        sd.companion = CompanionState(id="fixture_rook", name="Rook")
        return sd

    def test_no_hint_before_delay(self):
        sd = self._make_sd_with_companion(last_player_speech_time=time.time() - 10)
        bg, _, _ = _make_bg(session_data=sd)
        bg._quest_cache = [QUEST_WITH_BEATS]
        bg._scene_cache = SCENE_CACHE_FOR_BEATS
        bg._check_scene_beat_hints()
        assert len(bg._speech_queue) == 0

    def test_hint_advances_index(self):
        sd = self._make_sd_with_companion()
        bg, _, _ = _make_bg(session_data=sd)
        bg._quest_cache = [QUEST_WITH_BEATS]
        bg._scene_cache = SCENE_CACHE_FOR_BEATS
        bg._check_scene_beat_hints()
        assert len(bg._speech_queue) == 1
        assert "Hint A1" in bg._speech_queue[0].instructions
        bg._speech_queue.clear()
        bg._scene_hint_state["last_hint_time"] = time.time() - 50
        bg._check_scene_beat_hints()
        assert len(bg._speech_queue) == 1
        assert "Hint A2" in bg._speech_queue[0].instructions

    def test_beat_advances_when_hints_exhausted(self):
        sd = self._make_sd_with_companion()
        bg, _, _ = _make_bg(session_data=sd)
        bg._quest_cache = [QUEST_WITH_BEATS]
        bg._scene_cache = SCENE_CACHE_FOR_BEATS
        bg._check_scene_beat_hints()  # Hint A1
        bg._speech_queue.clear()
        bg._scene_hint_state["last_hint_time"] = time.time() - 50
        bg._check_scene_beat_hints()  # Hint A2
        bg._speech_queue.clear()
        bg._check_scene_beat_hints()
        assert bg._scene_hint_state["beat_index"] == 1
        assert bg._scene_hint_state["hint_index"] == 0

    def test_all_beats_exhausted_no_crash(self):
        past = time.time() - 70
        sd = _make_session_data(last_player_speech_time=past)
        bg, _, _ = _make_bg(session_data=sd)
        bg._quest_cache = [QUEST_WITH_BEATS]
        bg._scene_cache = SCENE_CACHE_FOR_BEATS
        bg._scene_hint_state = {
            "scene_id": "scene_road",
            "beat_index": 2,  # past all beats
            "hint_index": 0,
            "last_hint_time": 0.0,
        }
        bg._check_scene_beat_hints()
        assert len(bg._speech_queue) == 0

    def test_scene_change_resets_state(self):
        sd = self._make_sd_with_companion()
        bg, _, _ = _make_bg(session_data=sd)
        bg._quest_cache = [QUEST_WITH_BEATS]
        bg._scene_cache = SCENE_CACHE_FOR_BEATS
        bg._scene_hint_state = {
            "scene_id": "old_scene",
            "beat_index": 5,
            "hint_index": 3,
            "last_hint_time": 0.0,
        }
        bg._check_scene_beat_hints()
        assert bg._scene_hint_state["scene_id"] == "scene_road"
        assert bg._scene_hint_state["beat_index"] == 0
        assert bg._scene_hint_state["hint_index"] == 1  # advanced after delivery
        assert len(bg._speech_queue) == 1
        assert "Hint A1" in bg._speech_queue[0].instructions

    def test_no_hint_without_scenes(self):
        sd = _make_session_data(last_player_speech_time=time.time() - 50)
        bg, _, _ = _make_bg(session_data=sd)
        bg._quest_cache = [QUEST_NO_SCENES]
        bg._check_scene_beat_hints()
        assert len(bg._speech_queue) == 0

    def test_no_hint_with_empty_cache(self):
        sd = _make_session_data(last_player_speech_time=time.time() - 50)
        bg, _, _ = _make_bg(session_data=sd)
        bg._quest_cache = []
        bg._check_scene_beat_hints()
        assert len(bg._speech_queue) == 0


class TestDeliverSpeech:
    async def test_delivers_highest_priority(self):
        bg, _, session = _make_bg()
        bg._speech_queue = [
            PendingSpeech(priority=SpeechPriority.ROUTINE, instructions="low"),
            PendingSpeech(priority=SpeechPriority.CRITICAL, instructions="high"),
            PendingSpeech(priority=SpeechPriority.IMPORTANT, instructions="mid"),
        ]
        await bg._deliver_speech()
        session.generate_reply.assert_called_once()
        call_kwargs = session.generate_reply.call_args[1]
        assert call_kwargs["instructions"] == "high"
        assert len(bg._speech_queue) == 0

    async def test_a_handoff_that_never_finishes_draining_drops_one_speech_loudly(self, caplog, monkeypatch):
        import speech_delivery

        monkeypatch.setattr(speech_delivery, "DRAIN_RETRY_SECS", 0.05)
        bg, _, session = _make_bg()
        session.generate_reply.side_effect = RuntimeError(speech_delivery.DRAINING)
        bg._speech_queue = [PendingSpeech(priority=SpeechPriority.ROUTINE, instructions="hint")]
        await bg._deliver_speech()
        assert bg._speech_queue == []
        assert [r.levelname for r in caplog.records if "never finished draining" in r.message] == ["ERROR"]

    async def test_empty_queue_no_op(self):
        bg, _, session = _make_bg()
        await bg._deliver_speech()
        session.generate_reply.assert_not_called()


class TestRebuildWarmLayer:
    async def test_missing_location_is_used_without_refetching(self):
        bg, agent, _ = _make_bg()
        location = {"name": "Hall"}
        companion = CompanionState(id="fixture_rook", name="Rook")
        bg._sd.companion = companion
        with (
            _mock_db_for_warm_layer(),
            patch("db_content_queries.get_location", side_effect=[None, location]) as lookup,
        ):
            assert await bg._rebuild_warm_layer()
        lookup.assert_awaited_once()
        instructions = agent.update_instructions.call_args.args[0]
        assert "CURRENT SCENE" not in instructions
        assert "  go:" not in instructions
        assert "SESSION COMPANION — Rook" in instructions

    @patch("warm_prompts.build_warm_layer", new_callable=MagicMock)
    async def test_updates_instructions(self, mock_build):
        mock_build.return_value = "WARM CONTENT"
        bg, agent, _ = _make_bg()
        with _mock_db_for_warm_layer(location={"name": "Hall"}):
            await bg._rebuild_warm_layer()
        agent.update_instructions.assert_awaited_once()
        call_arg = agent.update_instructions.call_args[0][0]
        assert "WARM CONTENT" in call_arg
        assert bg._last_warm_layer == "WARM CONTENT"

    @patch("warm_prompts.build_warm_layer", new_callable=MagicMock)
    async def test_skips_if_unchanged(self, mock_build):
        mock_build.return_value = "SAME"
        bg, agent, _ = _make_bg()
        with _mock_db_for_warm_layer(location={"name": "Hall"}):
            await bg._rebuild_warm_layer()
            agent.update_instructions.reset_mock()
            bg._last_warm_layer = "SAME"
            await bg._rebuild_warm_layer()
        agent.update_instructions.assert_not_awaited()

    @pytest.mark.parametrize(
        "reader",
        [
            "db_content_queries.get_quest",
            "db_exit_queries.load_exit_facts",
            "db_relationship_queries.get_npc_dispositions",
        ],
    )
    async def test_handles_build_failure(self, reader, caplog):
        failure = OSError("DB down")
        bg, agent, _ = _make_bg()
        location = {
            "name": "Hall",
            "exits": {
                "north": {
                    "destination": "gate",
                    "requires": {"player_flag": "gate_open"},
                    "blocked_hint": "The gate holds.",
                }
            },
        }
        npc = {"id": "keeper", "name": "Keeper", "role": "guide"}
        quest = {
            "stages": [
                {
                    "completion_conditions": {
                        "type": "decision_made",
                        "decision": "choice",
                        "options": {"open": {}},
                    }
                }
            ]
        }
        with (
            _mock_db_for_warm_layer(location=location, npcs=[npc]),
            patch("db_quest_queries.get_player_quest_decisions", return_value={"quest": {"choice": "open"}}),
            patch("db_content_queries.get_quest", return_value=quest),
            patch("db_content_queries.get_all_locations", return_value={}),
            patch("db_exit_queries.load_exit_facts", return_value=GateFacts()),
            patch("db_relationship_queries.get_npc_dispositions", return_value={}),
        ):
            assert await bg._rebuild_warm_layer()
            instructions = agent.update_instructions.call_args.args[0]
            location["name"] = "Changed Hall"
            with patch(reader, side_effect=failure), caplog.at_level("ERROR", logger="divineruin.background"):
                assert not await bg._rebuild_warm_layer()
            agent.update_instructions.assert_awaited_once_with(instructions)
            peer = MagicMock(static_prompt=lambda _: "STATIC", update_instructions=AsyncMock())
            await bg.apply_cached_warm(peer)
            peer.update_instructions.assert_awaited_once_with(instructions)
            assert await bg._rebuild_warm_layer()
            assert "CURRENT SCENE — Changed Hall" in agent.update_instructions.call_args.args[0]
        [record] = [r for r in caplog.records if r.levelname == "ERROR"]
        assert record.message == "Warm layer build failed"
        assert record.exc_info is not None and record.exc_info[1] is failure


class TestGodWhisperFlow:
    def test_divine_favor_below_threshold_no_whisper(self):
        sd = _make_session_data(patron_id="kaelen")
        bg, _, _ = _make_bg(session_data=sd)
        events = [
            GameEvent(
                event_type=E.DIVINE_FAVOR_CHANGED,
                payload={"new_level": 20, "last_whisper_level": 0, "patron_id": "kaelen", "amount": 5},
            )
        ]
        bg._handle_events(events)
        assert len(bg._speech_queue) == 0

    def test_divine_favor_within_cooldown_no_whisper(self):
        sd = _make_session_data(patron_id="kaelen")
        bg, _, _ = _make_bg(session_data=sd)
        events = [
            GameEvent(
                event_type=E.DIVINE_FAVOR_CHANGED,
                payload={"new_level": 40, "last_whisper_level": 25, "patron_id": "kaelen", "amount": 5},
            )
        ]
        bg._handle_events(events)
        assert len(bg._speech_queue) == 0

    def test_divine_favor_after_cooldown_triggers(self):
        sd = _make_session_data(patron_id="fixture_wickwarden")
        bg, _, _ = _make_bg(session_data=sd)
        events = [
            GameEvent(
                event_type=E.DIVINE_FAVOR_CHANGED,
                payload={"new_level": 50, "last_whisper_level": 25, "patron_id": "fixture_wickwarden", "amount": 5},
            )
        ]
        bg._handle_events(events)
        assert len(bg._speech_queue) == 1
        assert "Lumen, the Wickwarden" in bg._speech_queue[0].instructions

    def test_world_event_god_whisper_queues(self):
        sd = _make_session_data(patron_id="kaelen")
        bg, _, _ = _make_bg(session_data=sd)
        events = [
            GameEvent(
                event_type=E.WORLD_EVENT,
                payload={"event_id": "god_whisper:player_patron", "patron_id": "kaelen"},
            )
        ]
        bg._handle_events(events)
        assert len(bg._speech_queue) == 1
        assert bg._speech_queue[0].priority == SpeechPriority.CRITICAL
        assert bg._speech_queue[0].stinger_sound == "god_whisper_stinger"

    def test_god_whisper_uses_correct_deity_profile(self):
        for deity_id, voice, personality in [
            ("kaelen", "FIXTURE_BRINDLE", "Sound like a calm watch captain."),
            ("fixture_wickwarden", "FIXTURE_LAMPLIGHTER", "Speak as Lumen, the Wickwarden."),
        ]:
            sd = _make_session_data(patron_id=deity_id)
            bg, _, _ = _make_bg(session_data=sd)
            events = [
                GameEvent(
                    event_type=E.DIVINE_FAVOR_CHANGED,
                    payload={"new_level": 25, "last_whisper_level": 0, "patron_id": deity_id, "amount": 5},
                )
            ]
            bg._handle_events(events)
            assert len(bg._speech_queue) == 1
            instructions = bg._speech_queue[0].instructions
            assert f"[{voice}, divine]" in instructions
            assert personality in instructions
