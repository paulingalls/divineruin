"""Malformed catalog traits and saved suppression must fail before mechanics are lost."""

from copy import deepcopy

import pytest
from combat.test_veilrender import boss_state
from creature_combat_helpers import validate_creature_stat_block

from combat_state import CombatState


@pytest.mark.parametrize(
    "key,field,value",
    [
        ("corruption_field", "dc", True),
        ("corruption_field", "save", "bogus"),
        ("corruption_field", "damage", "garbage"),
        ("corruption_field", "damage_type", "bogus"),
        ("corruption_field", "extra", 1),
        ("regeneration", "hp", True),
        ("regeneration", "hp", 0),
        ("regeneration", "narration_cue", ""),
        ("regeneration", "suppressed_cue", " "),
        ("regeneration", "resumed_cue", None),
        ("regeneration", "extra", 1),
    ],
)
def test_catalog_traits_fail_loud(key, field, value):
    _, _, row = boss_state()
    assert validate_creature_stat_block(row) == []
    row[key][field] = value
    assert validate_creature_stat_block(row)


@pytest.mark.parametrize(
    "key,value",
    [
        ("regeneration", None),
        ("corruption_field", None),
        ("radiant_suppression_pending", 1),
        ("regeneration_suppressed", "false"),
        ("veilrender_turn_round", True),
        ("veilrender_turn_round", 2),
        ("veilrender_turn_round", 0),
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
            assert validate_creature_stat_block(broken)


@pytest.mark.parametrize("stage", [None, True, 0, 2, 3])
def test_pulse_stage_contract(stage):
    _, _, row = boss_state()
    rider = row["actives"][1]["conditions_on_failure"][0]
    rider["stage"] = stage
    assert validate_creature_stat_block(row)
