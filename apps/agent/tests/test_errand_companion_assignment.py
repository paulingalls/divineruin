"""Validate companion voice and frame selection for errand narration."""

import pytest

from activity_templates import build_narration_prompt, get_companion_context
from companion_profiles import get_companion_profile

ASSIGNMENTS = [
    ("mage", "fixture_rook", "Rook"),
    ("spy", "fixture_kite", "Kite"),
]

_ERRAND_PARAMS = {"errand_type": "scout", "destination": "fixture_outer_quay", "dc": 12}


class TestNarrationVoice:
    def test_narration_prompt_voices_the_assigned_companion(self) -> None:
        companion_id = "fixture_rook"
        outcome = {
            "narrative_context": {
                "companion_id": companion_id,
                "errand_type": "scout",
                "destination": "fixture_outer_quay",
                "tier": "success",
            },
            "information_gained": ["The road is clear."],
            "decision_options": [{"id": "thank", "label": "Thank them"}],
        }

        prompt, voice_ids = build_narration_prompt("companion_errand", outcome)

        assert "Rook" in prompt
        assert voice_ids == [get_companion_profile(companion_id).voice_id]
        for other_id, other_name in ((c, n) for _a, c, n in ASSIGNMENTS if c != companion_id):
            assert other_name not in prompt
            assert other_id.upper() not in prompt

    def test_allowed_errand_with_missing_frame_refuses_narration(self, monkeypatch: pytest.MonkeyPatch) -> None:
        companion_id = "fixture_kite"
        monkeypatch.delitem(get_companion_profile(companion_id).errand_frames, "scout")
        outcome = {"narrative_context": {"companion_id": companion_id, "errand_type": "scout"}}

        with pytest.raises(ValueError, match=f"{companion_id}.*scout"):
            build_narration_prompt("companion_errand", outcome)

    def test_unknown_companion_has_no_errand_context(self):
        with pytest.raises(ValueError, match="companion_ghost"):
            get_companion_context("companion_ghost")
