import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from pack_files import pack_file
from sample_fixtures import make_context

from conditions import CONDITION_CATALOG
from item_effects import BLOCKABLE_CONDITIONS, CombatItemTraits, combat_traits, parse_item_row
from query_tools import _query_inventory_impl

ITEMS_PATH = pack_file("items.json")

STRUCTURED = {
    "cloak_steppe_winds": {"advantage_vs": ["prone", "push"]},
    "choirs_silence": {"condition_immunities": ["charmed", "frightened"]},
    "stillheart": {
        "condition_immunities": ["charmed"],
        "save_advantages": ["wisdom"],
    },
}

EXPECTED_TRAITS = {
    "cloak_steppe_winds": CombatItemTraits(
        advantage_vs={"prone": "Cloak of the Steppe Winds", "push": "Cloak of the Steppe Winds"}
    ),
    "choirs_silence": CombatItemTraits(
        condition_immunities={"charmed": "Choir's Silence", "frightened": "Choir's Silence"}
    ),
    "stillheart": CombatItemTraits(
        condition_immunities={"charmed": "Stillheart"},
        save_advantages={"wisdom": "Stillheart"},
    ),
}

DESCRIPTION_ONLY = {
    "backpack",
    "bedroll",
    "lantern_hooded",
    "oil_flask",
    "grappling_hook",
    "healers_kit",
    "thieves_tools",
    "climbing_kit",
    "tent_two",
    "ink_quill",
    "crystal_flask",
    "holy_symbol",
    "arcane_focus",
    "waterskin_full",
    "resonance_stabilizer",
    "anti_hollow_oil",
    "smoke_bomb",
    "lockpicks",
    "artificers_portable_lab",
    "veil_ward_anchor_small",
    "veil_ward_anchor_large",
    "veil_sight_lens",
    "ring_resonance_dampening",
    "potion_veil_walking",
    "climbers_kit",
    "healers_satchel",
    "ward_stone",
    "enchant_sharpen",
    "enchant_reinforce",
    "enchant_balance",
    "enchant_fireproof",
    "enchant_silk_grip",
    "enchant_minor",
    "enchant_elemental",
    "enchant_hollow_bane",
    "enchant_resonance_dampener",
    "enchant_supreme",
}


def _items():
    return {item["id"]: item for item in json.loads(ITEMS_PATH.read_text())}


def test_first_slice_has_exact_structured_effects_and_required_attunement():
    items = _items()
    for item_id, expected in STRUCTURED.items():
        item = items[item_id]
        assert item["attunement"] == {"kind": "required"}
        actual = {key: item["effects"][0][key] for key in expected}
        assert actual == expected
        assert combat_traits([item]) == EXPECTED_TRAITS[item_id]


def test_every_other_utility_effect_is_explicitly_description_only():
    items = _items()
    utility_ids = {
        item_id
        for item_id, item in items.items()
        if any(effect.get("type") == "utility" for effect in item.get("effects", []))
    }
    assert utility_ids == DESCRIPTION_ONLY | set(STRUCTURED)
    for item_id in DESCRIPTION_ONLY:
        for effect in items[item_id]["effects"]:
            assert not ({"condition_immunities", "save_advantages", "advantage_vs"} & effect.keys())
    assert combat_traits([items[item_id] for item_id in DESCRIPTION_ONLY]) == CombatItemTraits()


def test_blockable_conditions_partition_the_condition_catalog():
    catalog = frozenset(CONDITION_CATALOG)
    assert catalog >= BLOCKABLE_CONDITIONS
    assert catalog - BLOCKABLE_CONDITIONS == {
        "blessed",
        "shielded",
        "enraged",
        "inspired",
        "precise_strike",
        "iron_stance",
        "reckless_assault",
        "temporary_hollowed",
        "iron_resolve",
        "battle_cry",
        "war_cry_rally",
        "worthy_foe",
        "mark_of_justice",
        "incorporeal",
        "regenerating",
        "studied_weakness",
        "frost_slowed",
        "outlined",
        "guiding_light_mark",
        "invisible",
        "slowed",
        "reactions_suppressed",
        "divine_ward",
        "shield_of_faith",
        "beacon_of_hope",
        "protection_from_hollow",
    }


def test_fold_joins_duplicate_sources_deterministically():
    inventory = [
        {"name": "Zeta", "effects": [{"condition_immunities": ["charmed"]}]},
        {"name": "Alpha", "effects": [{"condition_immunities": ["charmed"]}]},
        {"name": "Alpha", "effects": [{"condition_immunities": ["charmed"]}]},
    ]
    assert combat_traits(inventory).condition_immunities == {"charmed": "Alpha, Zeta"}


@pytest.mark.asyncio
async def test_description_only_effects_reach_dm_verbatim():
    items = _items()
    inventory = [items[item_id] for item_id in sorted(DESCRIPTION_ONLY)]
    queries = MagicMock(get_player_inventory=AsyncMock(return_value=inventory))

    result = json.loads(await _query_inventory_impl(make_context(), queries=queries))

    expected_by_name = {item["name"]: item for item in inventory}
    assert len(result["items"]) == len(inventory)
    for returned in result["items"]:
        source = expected_by_name[returned["name"]]
        assert returned["description"] == source.get("description")
        assert returned["effects"] == source["effects"]


@pytest.mark.parametrize(
    "field, token",
    [
        ("condition_immunities", "blessed"),
        ("condition_immunities", "temporary_hollowed"),
        ("condition_immunities", "iron_resolve"),
        ("save_advantages", "luck"),
    ],
)
def test_item_admission_rejects_unknown_rules_tokens(field, token):
    item = _items()["stillheart"]
    item["effects"][0][field] = [token]
    with pytest.raises(ValueError, match=rf"stillheart.*{field}.*{token}"):
        parse_item_row("stillheart", item)
