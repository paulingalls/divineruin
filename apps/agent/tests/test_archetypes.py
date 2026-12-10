import pytest

from archetypes import (
    PoolFormula,
    get_archetype_chassis,
    is_known,
    is_loaded,
    parse_archetype_row,
    set_archetypes,
)

_WARRIOR_ROW = {
    "id": "warrior",
    "name": "Warrior",
    "category": "martial",
    "description": "A test archetype.",
    "card_description": "A test archetype.",
    "primary_attribute": "strength",
    "starting_gold": 0,
    "starting_kit": {"main_hand": None, "armor": None, "shield": None},
    "starting_spell_tiers": [],
    "hp": {"base": 12, "growth": 5, "category": "martial"},
    "resource": {
        "pattern": "stamina_only",
        "stamina_formula": {"base": 8, "attribute": "constitution", "level_divisor": 1},
        "focus_formula": None,
    },
    "save_proficiencies": ["strength", "constitution"],
    "armor_proficiencies": ["heavy", "medium", "light", "shield"],
    "weapon_proficiencies": ["martial", "simple"],
    "starting_skills": {"options": ["athletics", "perception", "survival"], "num_choices": 3},
    "veil_ward": None,
    "spell_tier_min_levels": {},
}


def test_parse_archetype_row_focus_only_has_null_stamina():
    row = {
        **_WARRIOR_ROW,
        "id": "mage",
        "resource": {
            "pattern": "focus_only",
            "stamina_formula": None,
            "focus_formula": {"base": 8, "attribute": "intelligence", "level_divisor": 1},
        },
    }
    c = parse_archetype_row("mage", row)
    assert c.resource.stamina_formula is None
    assert c.resource.focus_formula == PoolFormula(base=8, attribute="intelligence", level_divisor=1)


def test_parse_archetype_row_flat_secondary_pool_level_divisor_zero():
    row = {
        **_WARRIOR_ROW,
        "id": "druid",
        "resource": {
            "pattern": "focus_primary",
            "stamina_formula": {"base": 4, "attribute": "constitution", "level_divisor": 0},
            "focus_formula": {"base": 8, "attribute": "wisdom", "level_divisor": 1},
        },
    }
    c = parse_archetype_row("druid", row)
    assert c.resource.stamina_formula == PoolFormula(base=4, attribute="constitution", level_divisor=0)


def test_parse_archetype_row_fail_loud_names_the_row():
    bad = {k: v for k, v in _WARRIOR_ROW.items() if k != "hp"}
    with pytest.raises(ValueError, match="warrior"):
        parse_archetype_row("warrior", bad)


def test_parse_archetype_row_rejects_unknown_resource_pattern():
    bad = {**_WARRIOR_ROW, "resource": {**_WARRIOR_ROW["resource"], "pattern": "mana_only"}}
    with pytest.raises(ValueError, match=r"/resource/pattern"):
        parse_archetype_row("warrior", bad)


def test_get_archetype_chassis_unknown_raises():
    with pytest.raises(ValueError, match="unknown_archetype"):
        get_archetype_chassis("unknown_archetype")


def test_set_archetypes_seam_replaces_state():
    set_archetypes({"warrior": parse_archetype_row("warrior", _WARRIOR_ROW)})
    assert get_archetype_chassis("warrior").hp_base == 12
    with pytest.raises(ValueError):
        get_archetype_chassis("mage")


def test_is_loaded_reflects_population():
    assert is_loaded() is True
    set_archetypes({})
    assert is_loaded() is False
    set_archetypes({"warrior": parse_archetype_row("warrior", _WARRIOR_ROW)})
    assert is_loaded() is True


def test_is_known_true_for_a_loaded_archetype():
    assert is_known("warrior") is True


def test_is_known_false_for_an_unknown_id():
    assert is_known("not_a_real_archetype") is False


def test_is_known_false_when_registry_is_empty():
    set_archetypes({})
    assert is_known("warrior") is False
