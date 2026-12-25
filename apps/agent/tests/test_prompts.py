from datetime import UTC, datetime

from mode_prompts import DISPATCH_MODE_PROMPT
from prompt_world import prompts
from system_prompts import build_system_prompt
from training_rules import get_midpoint_decision, resolve_midpoint_decision
from warm_prompts import format_training_section

SAMPLE_AWAITING_TRAINING = {
    "id": "train_mid01",
    "activity_type": "technique_base",
    "state": "awaiting_decision",
    "data": {
        "program_name": "Combat Fundamentals",
        "decision_prompt": "Refine your stance: aggressive or defensive?",
        "decision_options": [
            {"id": "aggressive", "label": "Aggressive stance"},
            {"id": "defensive", "label": "Defensive stance"},
        ],
    },
}

SAMPLE_RUNNING_TRAINING = {
    "id": "train_run02",
    "activity_type": "spell_standard",
    "state": "running_first_half",
    "data": {"program_name": "Firebolt Study"},
}


class TestFormatTrainingSection:
    def test_empty_returns_none(self):
        assert format_training_section([]) is None

    def test_awaiting_decision_names_id_state_program_prompt_options(self):
        section = format_training_section([SAMPLE_AWAITING_TRAINING])
        assert section is not None
        assert section.startswith("ACTIVE TRAINING")
        assert "train_mid01" in section
        assert "awaiting_decision" in section
        assert "Combat Fundamentals" in section
        assert "aggressive or defensive" in section
        assert "Aggressive stance" in section
        assert "aggressive" in section
        assert "Defensive stance" in section
        assert "defensive" in section

    def test_running_cycle_has_id_and_state_but_no_options(self):
        section = format_training_section([SAMPLE_RUNNING_TRAINING])
        assert section is not None
        assert "train_run02" in section
        assert "running_first_half" in section
        assert "Firebolt Study" in section
        assert "Options:" not in section

    def test_multiple_active_cycles_all_listed(self):
        section = format_training_section([SAMPLE_AWAITING_TRAINING, SAMPLE_RUNNING_TRAINING])
        assert section is not None
        assert "train_mid01" in section
        assert "train_run02" in section


def test_every_system_prompt_heading_starts_its_own_line():
    prompt = build_system_prompt("accord_guild_hall")
    assert prompt.count("## ") == prompt.count("\n## ") > 0


class TestNavigationPromptIncluded:
    def test_system_prompt_includes_navigation(self):
        prompt = build_system_prompt("accord_guild_hall")
        assert 'kind="discover"' in prompt
        assert "Navigation" in prompt

    def test_navigation_prompt_nudges_scene_transition_narration(self):
        prompt = build_system_prompt("accord_guild_hall")
        assert "scene_transition" in prompt


class TestTrainingMidpointNarration:
    def test_prompt_names_the_state_the_training_resolve_really_returns(self):
        """Derive midpoint feedback from the same turn result the player receives."""
        decision = get_midpoint_decision("technique_base")
        result = resolve_midpoint_decision("technique_base", decision.options[0].id, datetime(2026, 1, 1, tzinfo=UTC))
        assert result.state, "the producer returned an empty state — the assertion below would be vacuous"
        assert result.state in DISPATCH_MODE_PROMPT, (
            f"dispatch prompt does not name the state resolve_activity(kind='training') returns ({result.state!r})"
        )


class TestRoleVoicesAreNotEnumerated:
    """Resolve voice ids through the registered producer, not a guessed role name."""

    def test_each_prompt_names_the_producer_once(self):
        for prompt in (prompts().exploration,):
            assert prompt.count('kind="settlement_population"') == 1

    def test_available_characters_appears_exactly_once(self):
        assert prompts().exploration.count("Available characters:") == 1
        assert prompts().exploration.count("Emotions:") == 1
