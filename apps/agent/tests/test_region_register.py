import inspect

from system_prompts import build_system_prompt


class TestSystemPromptRegionAgnostic:
    """Region flavor stays in the warm Stage register to preserve the cached static prefix."""

    def test_no_region_type_param(self):
        assert "region_type" not in inspect.signature(build_system_prompt).parameters

    def test_byte_identical_for_same_location(self):
        assert build_system_prompt("loc") == build_system_prompt("loc")

    def test_omits_region_prose(self):
        prompt = build_system_prompt("loc")
        for moved in (
            "wilderness travel",
            "dungeon exploration",
            "training hall",
            "No NPC commerce",
            "Traps and puzzles",
        ):
            assert moved not in prompt, f"region prose leaked into system prompt: {moved!r}"
