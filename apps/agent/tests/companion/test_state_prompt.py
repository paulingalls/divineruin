"""Tests for CompanionState/SessionData, prompt layers, and voice config."""

from dataclasses import asdict
from unittest.mock import AsyncMock, patch

import pytest

from session_data import (
    MAX_COMPANION_MEMORIES,
    CompanionState,
    SessionData,
)


class TestCompanionState:
    def test_default_values(self):
        cs = CompanionState(id="fixture_rook", name="Rook")
        assert cs.is_present is True
        assert cs.is_conscious is True
        assert cs.emotional_state == "steady"
        assert cs.session_count == 0
        assert cs.affinity == 0
        assert cs.session_memories == []
        assert cs.last_speech_time == 0.0

    def test_serialization(self):
        cs = CompanionState(id="fixture_rook", name="Rook", emotional_state="alert")
        d = asdict(cs)
        assert d["id"] == "fixture_rook"
        assert d["name"] == "Rook"
        assert d["emotional_state"] == "alert"
        assert d["is_conscious"] is True


class TestSessionDataCompanion:
    def test_has_companion_true(self):
        sd = SessionData(player_id="p1", location_id="loc")
        sd.companion = CompanionState(id="fixture_rook", name="Rook")
        assert sd.has_companion is True

    def test_has_companion_false_when_none(self):
        sd = SessionData(player_id="p1", location_id="loc")
        assert sd.has_companion is False

    def test_has_companion_false_when_not_present(self):
        sd = SessionData(player_id="p1", location_id="loc")
        sd.companion = CompanionState(id="fixture_rook", name="Rook", is_present=False)
        assert sd.has_companion is False

    def test_record_companion_memory(self):
        sd = SessionData(player_id="p1", location_id="loc")
        sd.companion = CompanionState(id="fixture_rook", name="Rook")
        sd.record_companion_memory("Traveled to the outer quay")
        assert "Traveled to the outer quay" in sd.companion.session_memories

    def test_record_companion_memory_caps_at_max(self):
        sd = SessionData(player_id="p1", location_id="loc")
        sd.companion = CompanionState(id="fixture_rook", name="Rook")
        for i in range(MAX_COMPANION_MEMORIES + 5):
            sd.record_companion_memory(f"Memory {i}")
        assert len(sd.companion.session_memories) == MAX_COMPANION_MEMORIES
        assert sd.companion.session_memories[0] == "Memory 5"

    def test_record_companion_memory_no_companion(self):
        sd = SessionData(player_id="p1", location_id="loc")
        sd.record_companion_memory("Should not crash")
        # No error raised


class TestCompanionPrompt:
    def test_system_prompt_includes_companion_when_present(self):
        from companion_profiles import get_companion_profile
        from system_prompts import build_system_prompt

        profile = get_companion_profile("fixture_rook")
        companion = CompanionState(id=profile.id, name=profile.name)
        prompt = build_system_prompt("fixture_quay", companion=companion)
        assert "Companion — Rook" in prompt
        assert "FIXTURE_ROOK" in prompt
        assert profile.speech_style in prompt

    def test_system_prompt_excludes_companion_when_none(self):
        from system_prompts import build_system_prompt

        prompt = build_system_prompt("fixture_quay", companion=None)
        assert "Companion — Rook" not in prompt

    def test_system_prompt_excludes_companion_when_not_present(self):
        from system_prompts import build_system_prompt

        companion = CompanionState(id="fixture_rook", name="Rook", is_present=False)
        prompt = build_system_prompt("fixture_quay", companion=companion)
        assert "Companion — Rook" not in prompt

    @patch("db_quest_queries.get_active_player_quests", new_callable=AsyncMock)
    @patch("db_relationship_queries.get_npc_dispositions", new_callable=AsyncMock)
    @patch("db_queries.get_npcs_at_location", new_callable=AsyncMock)
    @patch("db_content_queries.get_location", new_callable=AsyncMock)
    async def test_warm_layer_includes_companion(self, mock_loc, mock_npcs, mock_disp, mock_quests):
        from warm_prompts import build_warm_layer

        mock_loc.return_value = {
            "id": "test_loc",
            "name": "Test Location",
            "description": "A test.",
            "atmosphere": "calm",
            "exits": {},
        }
        mock_npcs.return_value = []
        mock_quests.return_value = []

        companion = CompanionState(
            id="fixture_rook",
            name="Rook",
            emotional_state="alert",
            session_count=6,  # floor rank 3 -> "trusted"
            session_memories=["Traveled to the outer quay", "Fought goblins"],
        )

        result = await build_warm_layer("test_loc", "p1", "evening", companion=companion)
        assert "COMPANION — Rook" in result
        assert "alert" in result
        assert "Relationship tier: trusted" in result
        assert "Traveled to the outer quay" in result

    @patch("db_quest_queries.get_active_player_quests", new_callable=AsyncMock)
    @patch("db_relationship_queries.get_npc_dispositions", new_callable=AsyncMock)
    @patch("db_queries.get_npcs_at_location", new_callable=AsyncMock)
    @patch("db_content_queries.get_location", new_callable=AsyncMock)
    async def test_warm_layer_shows_unconscious(self, mock_loc, mock_npcs, mock_disp, mock_quests):
        from warm_prompts import build_warm_layer

        mock_loc.return_value = {
            "id": "test_loc",
            "name": "Test",
            "description": "A test.",
            "atmosphere": "calm",
            "exits": {},
        }
        mock_npcs.return_value = []
        mock_quests.return_value = []

        companion = CompanionState(id="fixture_rook", name="Rook", is_conscious=False)

        result = await build_warm_layer("test_loc", "p1", "evening", companion=companion)
        assert "Conscious: no" in result

    @patch("db_quest_queries.get_active_player_quests", new_callable=AsyncMock)
    @patch("db_relationship_queries.get_npc_dispositions", new_callable=AsyncMock)
    @patch("db_queries.get_npcs_at_location", new_callable=AsyncMock)
    @patch("db_content_queries.get_location", new_callable=AsyncMock)
    async def test_warm_layer_no_companion_section_when_none(self, mock_loc, mock_npcs, mock_disp, mock_quests):
        from warm_prompts import build_warm_layer

        mock_loc.return_value = {
            "id": "test_loc",
            "name": "Test",
            "description": "A test.",
            "atmosphere": "calm",
            "exits": {},
        }
        mock_npcs.return_value = []
        mock_quests.return_value = []

        result = await build_warm_layer("test_loc", "p1", "evening", companion=None)
        assert "COMPANION" not in result


class TestRookVoiceRateOffset:
    def test_rook_rate_offset(self):
        from voices import get_voice_config

        cfg = get_voice_config("FIXTURE_ROOK", "neutral")
        # neutral rate = 0.95, offset = -0.05 -> 0.90
        assert cfg.speaking_rate == pytest.approx(0.90)
        assert cfg.inworld_markup == ""  # neutral has no markup
