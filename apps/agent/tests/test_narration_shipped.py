import pytest
from _narration_fixtures import _crafting_outcome, _training_outcome

from activity_templates import build_narration_prompt
from npcs import get_npc_sync

# Certifies the Grimjaw and Torin fallback identities used by production.
pytestmark = pytest.mark.pack_acceptance


class TestNarrationPersonaDerivation:
    """Read the persisted persona rather than a duplicated activity catalog."""

    def test_unknown_crafting_npc_falls_back_to_grimjaw(self):
        prompt, voices = build_narration_prompt("crafting", _crafting_outcome("does_not_exist"))
        grimjaw = get_npc_sync("grimjaw_blacksmith")
        assert grimjaw is not None
        assert voices == [grimjaw["voice_id"]]
        assert grimjaw["speech_style"] in prompt

    def test_unknown_mentor_falls_back_to_guildmaster(self):
        prompt, voices = build_narration_prompt("training", _training_outcome("does_not_exist"))
        torin = get_npc_sync("guildmaster_torin")
        assert torin is not None
        assert voices == [torin["voice_id"]]
        assert torin["speech_style"] in prompt
