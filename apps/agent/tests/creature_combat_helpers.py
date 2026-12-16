import json
from collections import Counter
from dataclasses import fields
from pathlib import Path

from pack_files import pack_file

from combat_participant import CombatParticipant
from creature_combat import translate_creature as translate_with_facts
from creature_loot_catalog import loot_ids
from creature_schema import validate_creature_stat_block as validate_with_facts
from encounter_registry import installed_families
from world_regions import region_ids

ROOT = Path(__file__).resolve().parents[3]
IDS = {
    "hollow_hollowmoth",
    "hollow_weaver",
    "hollow_shadeling",
    "hollow_wisp",
    "hollow_mawling",
    "hollowed_scout",
    "bandit",
    "bandit_captain",
    "ashmark_soldier",
    "ashmark_sergeant",
    "hollow_warden",
    "cultist",
    "cult_fanatic",
    "cult_leader",
    "hollow_knight",
}
ATTRIBUTES = dict(
    zip(
        ("STR", "DEX", "CON", "INT", "WIS", "CHA"),
        ("strength", "dexterity", "constitution", "intelligence", "wisdom", "charisma"),
        strict=True,
    )
)


def validate_creature_stat_block(row):
    return validate_with_facts(
        row,
        loot_ids=loot_ids(),
        regions_allowed=region_ids(),
        family_rules={family.key: family.creature_rules for family in installed_families()},
    )


def translate_creature(row, **kwargs):
    kwargs.setdefault("loot_ids", loot_ids())
    kwargs.setdefault("regions_allowed", region_ids())
    return translate_with_facts(row, **kwargs)


def catalog():
    return json.loads((pack_file("creatures.json")).read_text())


def family_row(key: str) -> dict:
    return next(row for row in catalog() if row.get("encounter_family") == key)


def family_template(key: str) -> str:
    owner = family_row(key)["id"]
    templates = json.loads(pack_file("encounter_templates.json").read_text())
    return next(row["id"] for row in templates if any(enemy["creature_id"] == owner for enemy in row["enemies"]))


def selected(rows=None, validator=validate_creature_stat_block):
    rows = catalog() if rows is None else rows
    assert rows
    assert Counter(r["id"] for r in rows if r["id"] in IDS) == Counter({key: 1 for key in IDS})
    result = [r for r in rows if r["id"] in IDS]
    for row in result:
        assert validator(row) == []
    return result


def row(key):
    return next(r for r in selected() if r["id"] == key)


def participant(enemy):
    keys = {f.name for f in fields(CombatParticipant)} - {"hp_current", "hp_max", "type", "initiative"}
    return CombatParticipant(
        **{k: v for k, v in enemy.items() if k in keys},
        type="enemy",
        initiative=10,
        hp_current=enemy["hp"],
        hp_max=enemy["hp"],
    )
