import json
from pathlib import Path

import pytest
from pack_files import pack_file

import combat_ability_save
import conditions

pytestmark = pytest.mark.shipped_pack_pending

REPO_ROOT = Path(__file__).resolve().parents[4]
ABILITIES_PATH = pack_file("archetype_abilities.json")
SPELLS_PATH = pack_file("spells.json")
NO_SAVE_BUFF_CONDITIONS = frozenset({"inspired", "precise_strike", "iron_stance"})
SPELL_BUFF_CONDITIONS = combat_ability_save.BENEFICIAL_CONDITIONS


def _assert_no_hostile_condition_ability_omits_its_save(rows: list[dict[str, object]]) -> None:
    condition_rows = [row for row in rows if isinstance(row, dict) and "applies_condition" in row]
    assert condition_rows, rows
    violations = {
        row["id"]: row["applies_condition"]
        for row in condition_rows
        if "save" not in row
        and row["applies_condition"] not in NO_SAVE_BUFF_CONDITIONS
        and (row["id"], row["applies_condition"]) != ("rogue_dirty_trick", "shaken")
    }
    assert not violations, violations


def _assert_exempt_conditions_are_catalog_buffs(exempt: frozenset[str]) -> None:
    effects = [conditions.CONDITION_CATALOG[condition] for condition in exempt]
    not_buffs = [
        effect
        for effect in effects
        if not (effect.bonus_die or effect.advantage_scopes or "saving_throw_advantage" in effect.restrictions)
    ]
    assert not not_buffs, not_buffs


def _assert_no_hostile_condition_spell(rows: list[dict[str, object]]) -> None:
    condition_rows = [row for row in rows if isinstance(row, dict) and "applies_condition" in row]
    assert condition_rows, rows
    violations = {
        row["id"]: row["applies_condition"]
        for row in condition_rows
        if row["applies_condition"] not in SPELL_BUFF_CONDITIONS
    }
    assert not violations, violations


def test_no_hostile_condition_ability_omits_its_save():
    _assert_no_hostile_condition_ability_omits_its_save(json.loads(ABILITIES_PATH.read_text()))


def test_no_hostile_condition_spell_bypasses_the_target_gate():
    _assert_no_hostile_condition_spell(json.loads(SPELLS_PATH.read_text()))


def test_exempt_conditions_are_catalog_buffs():
    _assert_exempt_conditions_are_catalog_buffs(NO_SAVE_BUFF_CONDITIONS)


def test_spell_exemptions_are_exactly_the_runtime_beneficial_conditions():
    assert {
        "blessed",
        "invisible",
        "shielded",
        "enraged",
        "inspired",
        "precise_strike",
        "iron_stance",
        "divine_ward",
        "beacon_of_hope",
        "protection_from_hollow",
    } == SPELL_BUFF_CONDITIONS
