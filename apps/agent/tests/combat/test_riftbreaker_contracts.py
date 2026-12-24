"""Malformed catalog traits and saved suppression must fail before mechanics are lost."""

from copy import deepcopy

import pytest
from combat.test_riftbreaker import boss_state
from creature_combat_helpers import validate_creature_stat_block

from combat_state import CombatState


@pytest.mark.parametrize(
    "key,field,value,diagnostic",
    [
        ("corruption_field", "dc", True, "corruption_field.dc: invalid"),
        ("corruption_field", "save", "bogus", "corruption_field.save: invalid"),
        ("corruption_field", "damage", "garbage", "corruption_field.damage: invalid"),
        ("corruption_field", "damage_type", "bogus", "corruption_field.damage_type: invalid"),
        (
            "corruption_field",
            "extra",
            1,
            "corruption_field: expected exact fields ['damage', 'damage_type', 'dc', 'save']",
        ),
        ("regeneration", "hp", True, "regeneration.hp: invalid"),
        ("regeneration", "hp", 0, "regeneration.hp: invalid"),
        ("regeneration", "narration_cue", "", "regeneration.narration_cue: invalid"),
        ("regeneration", "suppressed_cue", " ", "regeneration.suppressed_cue: invalid"),
        ("regeneration", "resumed_cue", None, "regeneration.resumed_cue: invalid"),
        (
            "regeneration",
            "extra",
            1,
            "regeneration: expected exact fields ['hp', 'narration_cue', 'resumed_cue', 'suppressed_cue']",
        ),
    ],
)
def test_catalog_traits_fail_loud(key, field, value, diagnostic):
    _, _, row = boss_state()
    assert validate_creature_stat_block(row) == []
    row[key][field] = value
    assert validate_creature_stat_block(row) == [diagnostic]


def test_turn_traits_require_riftbreaker_owner():
    _, _, row = boss_state()
    row["id"] = "other_creature"
    assert validate_creature_stat_block(row) == ["turn traits: require Riftbreaker catalog owner"]


def test_corruption_field_requires_positive_aura():
    _, _, row = boss_state()
    row["hollow"]["corruption_aura"] = 0
    assert validate_creature_stat_block(row) == ["corruption_field: requires positive hollow.corruption_aura"]


@pytest.mark.parametrize(
    "key,value",
    [
        ("regeneration", None),
        ("corruption_field", None),
        ("radiant_suppression_pending", 1),
        ("regeneration_suppressed", "false"),
        ("riftbreaker_turn_round", True),
        ("riftbreaker_turn_round", 2),
        ("riftbreaker_turn_round", 0),
    ],
)
def test_snapshot_traits_fail_loud(key, value):
    state, _, _ = boss_state()
    snapshot = state.to_dict()
    assert CombatState.from_dict(snapshot).to_dict() == snapshot
    snapshot["participants"][1][key] = value
    with pytest.raises(ValueError):
        CombatState.from_dict(snapshot)


@pytest.mark.parametrize("condition,duration", [("poisoned", None), ("prone", 0), ("hollowed", False)])
def test_permanent_rider_floor(condition, duration):
    _, _, row = boss_state()
    rider = {"applies_condition": condition, "duration": duration}
    if condition == "hollowed":
        rider["stage"] = 1
    row["actives"][0]["conditions_on_failure"] = [rider]
    assert any("conditions_on_failure.duration" in error for error in validate_creature_stat_block(row))


def test_missing_nested_fields():
    _, _, row = boss_state()
    for key in ("regeneration", "corruption_field"):
        for field in row[key]:
            broken = deepcopy(row)
            del broken[key][field]
            assert validate_creature_stat_block(broken) == [f"{key}: expected exact fields {sorted(row[key])}"]


@pytest.mark.parametrize("stage", [None, True, 0, 2, 3])
def test_pulse_stage_contract(stage):
    _, _, row = boss_state()
    rider = row["actives"][1]["conditions_on_failure"][0]
    rider["stage"] = stage
    assert validate_creature_stat_block(row)
