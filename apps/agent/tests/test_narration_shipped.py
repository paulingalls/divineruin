import pytest

from activity_templates import build_narration_prompt
from npcs import get_npc_sync

# Certifies the Grimjaw and Torin fallback identities used by production.
pytestmark = pytest.mark.pack_acceptance


class TestNarrationPersonaDerivation:
    """Read the persisted persona rather than a duplicated activity catalog."""

    def _crafting_outcome(self, npc_id):
        return {
            "tier": "success",
            "narrative_context": {
                "tier": "success",
                "roll": 18,
                "dc": 11,
                "recipe_name": "Iron Sword",
                "npc_id": npc_id,
            },
            "decision_options": [{"id": "keep", "label": "Keep it"}],
        }

    def _training_outcome(self, mentor_id):
        return {
            "tier": "breakthrough",
            "stat_gains": {"strength": 1},
            "narrative_context": {
                "tier": "breakthrough",
                "roll": 20,
                "dc": 13,
                "training_stat": "strength",
                "training_skill": None,
                "mentor_id": mentor_id,
            },
            "decision_options": [{"id": "rest", "label": "Rest"}],
        }

    def test_unknown_crafting_npc_falls_back_to_grimjaw(self):
        prompt, voices = build_narration_prompt("crafting", self._crafting_outcome("does_not_exist"))
        grimjaw = get_npc_sync("grimjaw_blacksmith")
        assert grimjaw is not None
        assert voices == [grimjaw["voice_id"]]
        assert grimjaw["speech_style"] in prompt

    def test_unknown_mentor_falls_back_to_guildmaster(self):
        prompt, voices = build_narration_prompt("training", self._training_outcome("does_not_exist"))
        torin = get_npc_sync("guildmaster_torin")
        assert torin is not None
        assert voices == [torin["voice_id"]]
        assert torin["speech_style"] in prompt
