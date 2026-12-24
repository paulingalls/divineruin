"""Racial modifier rows are heterogeneous; callers forward each race-specific shape without coercion."""

import json

import pytest
from pack_files import pack_file

from racial_resonance import (
    compute_flickering_bonus,
    get_racial_resonance_modifier,
    parse_racial_resonance_row,
    set_racial_bonuses,
)

# The complete shipped racial catalog and its modifier consumers.
pytestmark = pytest.mark.pack_acceptance

CONTENT_PATH = pack_file("racial_resonance_bonuses.json")


def _seed_from_content() -> None:
    raw = json.loads(CONTENT_PATH.read_text())
    set_racial_bonuses({row["id"]: parse_racial_resonance_row(row["id"], row) for row in raw})


def test_get_modifier_unknown_race_raises():
    _seed_from_content()
    with pytest.raises(ValueError, match="orc"):
        get_racial_resonance_modifier("orc", "decay_bonus")


def test_get_modifier_unknown_type_for_known_race_raises():
    _seed_from_content()
    with pytest.raises(ValueError, match=r"primal_reduction|korath|decay_bonus"):
        get_racial_resonance_modifier("korath", "decay_bonus")


def test_flickering_bonus_thessyn_at_threshold_returns_seeded_bonus():
    _seed_from_content()
    assert compute_flickering_bonus("thessyn", 10) == 1


def test_flickering_bonus_thessyn_below_threshold_returns_zero():
    _seed_from_content()
    assert compute_flickering_bonus("thessyn", 9) == 0


@pytest.mark.parametrize("race", ["human", "korath", "fennick", "draethar", "elari"])
def test_flickering_bonus_non_thessyn_is_zero_at_any_count(race):
    _seed_from_content()
    assert compute_flickering_bonus(race, 50) == 0


@pytest.mark.parametrize("session_count,expected", [(0, 0), (9, 0), (10, 1), (50, 1)])
def test_flickering_bonus_gate_flips_at_ten_for_thessyn(session_count, expected):
    _seed_from_content()
    assert compute_flickering_bonus("thessyn", session_count) == expected
