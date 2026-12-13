import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from pack_files import pack_file
from sample_fixtures import make_context

from item_effects import CombatItemTraits, combat_traits
from query_tools import _query_inventory_impl

# Certifies authored structured effects and description-only items.
pytestmark = pytest.mark.pack_acceptance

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


def test_named_description_only_items_have_no_mechanical_traits():
    items = _items()
    for item_id in DESCRIPTION_ONLY:
        for effect in items[item_id]["effects"]:
            assert not ({"condition_immunities", "save_advantages", "advantage_vs"} & effect.keys())
    assert combat_traits([items[item_id] for item_id in DESCRIPTION_ONLY]) == CombatItemTraits()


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
