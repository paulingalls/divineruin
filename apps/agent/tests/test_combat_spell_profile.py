"""The complete catalog inventory and strict damage-profile input boundary."""

import json
from copy import deepcopy

import pytest
from pack_files import pack_file

from spells import parse_spell_row

pytestmark = pytest.mark.shipped_pack_pending

CONTENT = pack_file("spells.json")


def test_authored_combat_profiles_survive_load():
    rows = json.loads(CONTENT.read_text())
    assert rows
    for row in rows:
        spell = parse_spell_row(row["id"], row)
        assert spell.save_condition == row.get("save_condition")
        assert spell.combat_damage == row.get("combat_damage")


@pytest.mark.parametrize(
    "change",
    [
        {"resolution": "typo"},
        {"unknown": True},
        {"components": []},
        {"components": [{"dice": "-1d6", "damage_type": "force"}]},
        {"components": [{"dice": "1d6", "damage_type": "typo"}]},
        {"attribute": "typo"},
        {"ranged": 1},
        {"damage_attribute": 1},
        {"scaling": [[5, 2], [4, 3]]},
        {"scaling": []},
        {"projectiles": 0},
        {"restriction": "typo"},
        {"deferred": ""},
        {"recipients": {"shape": "radius", "radius_ft": 0, "placements": 1}},
        {"recipients": {"shape": "line", "length_ft": 100}},
        {"recipients": {"shape": "cone"}},
        {"components": [{"dice": "1d6", "damage_type": "choice"}]},
        {"resolution": "save", "save": "wisdom", "half": "yes"},
        {"resolution": "deferred", "deferred": " "},
        {"rider": {"condition": "typo", "expires": "target_turn_end"}},
        {"rider": {"condition": "reactions_suppressed", "expires": "target_turn_end"}},
        {"rider": {"condition": "stunned", "expires": "caster_turn_start"}},
    ],
)
def test_malformed_profile_fails_at_real_spell_parser(change):
    row = deepcopy(next(r for r in json.loads(CONTENT.read_text()) if r["id"] == "arcane_bolt"))
    if change.get("resolution") == "deferred":
        row["combat_damage"] = change
    else:
        row["combat_damage"].update(change)
    with pytest.raises(ValueError, match="combat_damage"):
        parse_spell_row(row["id"], row)


@pytest.mark.parametrize(
    "spell_id, field",
    [
        ("arcane_bolt", "attribute"),
        ("arcane_bolt", "ranged"),
        ("arcane_fireball", "save"),
        ("arcane_fireball", "half"),
        ("arcane_elemental_burst", "choices"),
        ("arcane_spark", "components"),
        ("divine_spiritual_weapon", "deferred"),
    ],
)
def test_damage_resolution_requires_its_inputs(spell_id: str, field: str) -> None:
    row = next(row for row in json.loads(CONTENT.read_text()) if row["id"] == spell_id)
    del row["combat_damage"][field]
    with pytest.raises(ValueError, match=rf"{spell_id}: /combat_damage/{field}:"):
        parse_spell_row(spell_id, row)


def test_wild_shape_forms_cannot_repeat_a_creature() -> None:
    row = next(row for row in json.loads(CONTENT.read_text()) if row["id"] == "primal_wild_shape")
    row["wild_shape"]["forms"].append(dict(row["wild_shape"]["forms"][0]))
    with pytest.raises(ValueError, match="repeated creature id"):
        parse_spell_row(row["id"], row)
