from typing import get_args

import pytest

from training_rules import (
    TRAINING_ACTIVITY_CONFIG,
    MidpointDecision,
    TrainingActivityType,
    get_cycles_required,
    get_midpoint_decision,
)

# Certifies authored training durations, cycle counts and midpoint choices.
pytestmark = pytest.mark.pack_acceptance

ALL_ACTIVITY_TYPES: tuple[TrainingActivityType, ...] = get_args(TrainingActivityType)


class TestConfig:
    def test_all_activity_types_present(self) -> None:
        assert set(TRAINING_ACTIVITY_CONFIG.keys()) == set(ALL_ACTIVITY_TYPES)

    def test_duration_ranges_are_positive(self) -> None:
        for atype, cfg in TRAINING_ACTIVITY_CONFIG.items():
            dur = cfg.duration
            assert dur.first_half_min > 0, f"{atype} first_half_min"
            assert dur.first_half_max >= dur.first_half_min, f"{atype} first_half range"
            assert dur.second_half_min > 0, f"{atype} second_half_min"
            assert dur.second_half_max >= dur.second_half_min, f"{atype} second_half range"


class TestGetMidpointDecision:
    @pytest.mark.parametrize("atype", ALL_ACTIVITY_TYPES)
    def test_each_type_has_two_options(self, atype: TrainingActivityType) -> None:
        decision = get_midpoint_decision(atype)
        assert isinstance(decision, MidpointDecision)
        assert len(decision.options) == 2

    @pytest.mark.parametrize("atype", ALL_ACTIVITY_TYPES)
    def test_options_have_ids_labels_and_bonuses(self, atype: TrainingActivityType) -> None:
        decision = get_midpoint_decision(atype)
        for opt in decision.options:
            assert opt.id, f"{atype} option missing id"
            assert opt.label, f"{atype} option missing label"
            assert isinstance(opt.micro_bonus, dict)

    def test_prompt_not_empty(self) -> None:
        decision = get_midpoint_decision("spell_cantrip")
        assert len(decision.prompt) > 10


class TestDurationRanges:
    EXPECTED_RANGES = [
        ("spell_cantrip", 5 * 3600, 9 * 3600),  # 5-9 hours
        ("spell_minor", 6 * 3600, 10 * 3600),  # 6-10 hours
        ("spell_standard", 7 * 3600, 11 * 3600),  # 7-11 hours
        ("spell_major", 7 * 3600, 11 * 3600),  # 7-11 (standard/major row)
        ("spell_supreme", 9 * 3600, 14 * 3600),  # 9-14 hours
        ("recipe_study", 5 * 3600, 9 * 3600),  # 5-9 hours
        ("technique_base", 7 * 3600, 11 * 3600),  # 7-11 hours
        ("technique_mentor", 9 * 3600, 13 * 3600),  # 9-13 hours
        ("skill_practice", 5 * 3600, 8 * 3600),  # 5-8 hours
    ]

    @pytest.mark.parametrize("atype,min_total,max_total", EXPECTED_RANGES)
    def test_total_duration_within_documented_range(
        self,
        atype: str,
        min_total: int,
        max_total: int,
    ) -> None:
        dur = TRAINING_ACTIVITY_CONFIG[atype].duration  # type: ignore[index]
        actual_min = dur.first_half_min + dur.second_half_min
        actual_max = dur.first_half_max + dur.second_half_max
        assert actual_min >= min_total, f"{atype} min total too low"
        assert actual_max <= max_total, f"{atype} max total too high"


class TestCyclesRequired:
    @pytest.mark.parametrize(
        "activity_type,expected",
        [
            ("spell_cantrip", 1),
            ("spell_minor", 2),
            ("spell_standard", 3),
            ("spell_major", 5),
            ("spell_supreme", 8),
        ],
    )
    def test_returns_tier_cycle_count(self, activity_type: str, expected: int) -> None:
        assert get_cycles_required(activity_type) == expected

    def test_returns_mentor_variant_cycle_count(self) -> None:
        assert get_cycles_required("technique_mentor_variant") == 3
