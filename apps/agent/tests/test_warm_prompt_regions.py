from prompt_fixtures import sample_combat_state

from warm_prompts import build_full_prompt, format_combat_hot_line


class TestBuildFullPrompt:
    def test_combines_layers(self):
        result = build_full_prompt("STATIC", "WARM")
        assert "STATIC" in result
        assert "WARM" in result
        assert "---" in result

    def test_empty_warm_layer(self):
        result = build_full_prompt("STATIC", "")
        assert result == "STATIC"


class TestCombatHotLine:
    def test_renders_round_and_each_participant_status(self):
        line = format_combat_hot_line(sample_combat_state(round_number=2, hp_current=8))
        assert line == "[COMBAT Round 2: Kael(healthy), Grosh(bloodied)]"

    def test_fallen_participant_reads_as_fallen(self):
        line = format_combat_hot_line(sample_combat_state(hp_current=0, is_fallen=True))
        assert line is not None
        assert "Grosh(fallen)" in line

    def test_none_when_not_in_combat(self):
        assert format_combat_hot_line(None) is None
