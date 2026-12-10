import json

import pytest
from pack_files import pack_file

from dice import roll
from leveling import (
    LEVEL_PROGRESSION,
    LevelProgression,
    LevelUpRewards,
    build_level_up_payload,
    build_level_up_payload_for_archetype,
    cantrip_damage_dice,
    get_level_up_rewards,
    get_milestone_narration,
)
from rules_engine import proficiency_bonus

pytestmark = pytest.mark.shipped_pack_pending


class TestLevelProgressionTable:
    def test_all_20_levels_present(self) -> None:
        assert set(LEVEL_PROGRESSION.keys()) == set(range(1, 21))

    def test_proficiency_matches_rules_engine(self) -> None:
        for level in range(1, 21):
            entry = LEVEL_PROGRESSION[level]
            expected = proficiency_bonus(level)
            assert entry.proficiency_bonus == expected, (
                f"L{level}: progression says +{entry.proficiency_bonus}, rules_engine says +{expected}"
            )

    def test_attribute_points_at_correct_levels(self) -> None:
        for level in range(1, 21):
            entry = LEVEL_PROGRESSION[level]
            if level in {4, 8, 12, 16, 20}:
                assert entry.attribute_points == 2, f"L{level} should grant 2 attribute points"
            else:
                assert entry.attribute_points == 0, f"L{level} should grant 0 attribute points"

    def test_total_attribute_points_is_10(self) -> None:
        total = sum(LEVEL_PROGRESSION[lvl].attribute_points for lvl in range(1, 21))
        assert total == 10

    def test_specialization_fork_only_at_l5(self) -> None:
        for level in range(1, 21):
            entry = LEVEL_PROGRESSION[level]
            if level == 5:
                assert entry.specialization_fork is True
            else:
                assert entry.specialization_fork is False, f"L{level} should not have specialization fork"

    def test_milestone_levels_have_descriptions(self) -> None:
        milestone_levels = {5, 10, 15, 20}
        for level in milestone_levels:
            entry = LEVEL_PROGRESSION[level]
            assert entry.milestone_type is not None, f"L{level} should have a milestone type"
            assert entry.milestone_description is not None, f"L{level} should have a milestone description"
            assert len(entry.milestone_description) > 0, f"L{level} description should be non-empty"

    def test_entries_are_frozen(self) -> None:
        entry = LEVEL_PROGRESSION[1]
        assert isinstance(entry, LevelProgression)
        with pytest.raises(AttributeError):
            entry.level = 99  # type: ignore[misc]


class TestGetLevelUpRewards:
    def test_single_level_no_milestone(self) -> None:
        rewards = get_level_up_rewards(1, 2)
        assert isinstance(rewards, LevelUpRewards)
        assert rewards.attribute_points == 0
        assert rewards.specialization_fork is False
        assert rewards.milestones == []

    def test_single_level_with_attributes_l3_to_l4(self) -> None:
        rewards = get_level_up_rewards(3, 4)
        assert rewards.attribute_points == 2
        assert rewards.specialization_fork is False

    def test_multi_level_accumulation_l1_to_l8(self) -> None:
        rewards = get_level_up_rewards(1, 8)
        assert rewards.attribute_points == 4
        assert rewards.specialization_fork is True

    def test_l1_to_l20_gives_10_attribute_points(self) -> None:
        rewards = get_level_up_rewards(1, 20)
        assert rewards.attribute_points == 10
        assert rewards.specialization_fork is True

    def test_proficiency_change_detected(self) -> None:
        rewards = get_level_up_rewards(6, 7)
        assert rewards.proficiency_changed is True
        assert rewards.new_proficiency_bonus == 2

    def test_no_proficiency_change(self) -> None:
        rewards = get_level_up_rewards(1, 2)
        assert rewards.proficiency_changed is False
        assert rewards.new_proficiency_bonus == 1

    def test_proficiency_change_l13_to_l14(self) -> None:
        rewards = get_level_up_rewards(13, 14)
        assert rewards.proficiency_changed is True
        assert rewards.new_proficiency_bonus == 3

    def test_milestones_collected(self) -> None:
        rewards = get_level_up_rewards(4, 5)
        assert len(rewards.milestones) == 1
        assert rewards.milestones[0]["level"] == 5
        assert rewards.milestones[0]["type"] == "specialization"

    def test_same_level_returns_empty(self) -> None:
        rewards = get_level_up_rewards(5, 5)
        assert rewards.attribute_points == 0
        assert rewards.specialization_fork is False
        assert rewards.milestones == []
        assert rewards.proficiency_changed is False

    def test_from_level_greater_than_to_level_returns_empty(self) -> None:
        rewards = get_level_up_rewards(10, 5)
        assert rewards.attribute_points == 0
        assert rewards.milestones == []


class TestGetMilestoneNarration:
    def test_l10_has_narration(self) -> None:
        narration = get_milestone_narration(10)
        assert narration is not None
        assert len(narration) > 20

    def test_l2_returns_none(self) -> None:
        narration = get_milestone_narration(2)
        assert narration is None

    def test_l5_mentions_specialization_or_path(self) -> None:
        narration = get_milestone_narration(5)
        assert narration is not None
        text = narration.lower()
        assert "specializ" in text or "path" in text or "fork" in text

    def test_l20_mentions_capstone_or_legend(self) -> None:
        narration = get_milestone_narration(20)
        assert narration is not None
        text = narration.lower()
        assert "capstone" in text or "legend" in text or "ultimate" in text


class TestLevelUpE2E:
    def test_l9_to_l10_produces_archetype_milestone(self) -> None:
        rewards = get_level_up_rewards(9, 10)
        payload = build_level_up_payload_for_archetype(9, rewards, "guardian")
        (milestone,) = payload["milestones"]
        assert milestone["type"] == "archetype_milestone"
        progression = pack_file("level_progression.json")
        authored = next(row for row in json.loads(progression.read_text()) if row["id"] == "level_10")
        assert milestone["description"] == authored["milestone_description"]
        assert "Extra Attack for Warrior, Skirmisher, Paladin, Guardian." in milestone["description"]


class TestCantripDamageDice:
    def test_bracket_1d6_levels_1_to_4(self) -> None:
        for level in range(1, 5):
            assert cantrip_damage_dice(level) == "1d6", f"L{level} should be 1d6"

    def test_bracket_2d6_levels_5_to_10(self) -> None:
        for level in range(5, 11):
            assert cantrip_damage_dice(level) == "2d6", f"L{level} should be 2d6"

    def test_bracket_3d6_levels_11_to_16(self) -> None:
        for level in range(11, 17):
            assert cantrip_damage_dice(level) == "3d6", f"L{level} should be 3d6"

    def test_bracket_4d6_levels_17_to_20(self) -> None:
        for level in range(17, 21):
            assert cantrip_damage_dice(level) == "4d6", f"L{level} should be 4d6"

    def test_bracket_boundaries(self) -> None:
        assert cantrip_damage_dice(4) == "1d6"
        assert cantrip_damage_dice(5) == "2d6"
        assert cantrip_damage_dice(10) == "2d6"
        assert cantrip_damage_dice(11) == "3d6"
        assert cantrip_damage_dice(16) == "3d6"
        assert cantrip_damage_dice(17) == "4d6"

    def test_level_below_1_raises(self) -> None:
        with pytest.raises(ValueError):
            cantrip_damage_dice(0)

    def test_level_above_20_raises(self) -> None:
        with pytest.raises(ValueError):
            cantrip_damage_dice(21)

    def test_every_level_returns_rollable_spec_no_gap(self) -> None:
        for level in range(1, 21):
            spec = cantrip_damage_dice(level)
            result = roll(spec)
            assert result.total >= 1, f"L{level} spec {spec!r} rolled non-positive"


class TestArchetypePayload:
    def test_includes_base_payload_fields_unchanged(self) -> None:
        rewards = get_level_up_rewards(1, 5)
        base = build_level_up_payload(1, rewards)
        joined = build_level_up_payload_for_archetype(1, rewards, "warrior")
        assert joined == base

    def test_unknown_archetype_raises(self) -> None:
        rewards = get_level_up_rewards(1, 2)
        with pytest.raises(ValueError):
            build_level_up_payload_for_archetype(1, rewards, "invalid_archetype")
