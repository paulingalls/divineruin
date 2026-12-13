import json

import pytest
from pack_files import pack_file

from conditions import CONDITION_CATALOG
from item_effects import BLOCKABLE_CONDITIONS, combat_traits, parse_item_row

pytestmark = pytest.mark.shipped_pack_pending

ITEMS_PATH = pack_file("items.json")


def _items():
    return {item["id"]: item for item in json.loads(ITEMS_PATH.read_text())}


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
