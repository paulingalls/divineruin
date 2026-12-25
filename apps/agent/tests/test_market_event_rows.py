import json

import pytest
from pack_files import pack_file

pytestmark = pytest.mark.pack_acceptance

STOCK_TAGS = {
    ("healing",): (
        "antidote_basic antitoxin healers_kit healing_potion healing_potion_minor "
        "healing_potion_standard restoration_salve smelling_salts specialty_antidote"
    ),
    ("healing", "crafting_material"): "dried_herbs",
    ("anti-hollow", "divine"): "holy_water",
    ("divine",): "holy_symbol",
    ("divine", "imported"): "sealed_temple_reliquary",
    ("food",): "rations_basic",
    ("travel",): (
        "backpack bedroll climbing_kit grappling_hook lantern_hooded oil_flask rope_hemp tent_two torch_bundle waterskin"
    ),
    ("luxury",): "common_gem quality_gem rare_gem jewelry enchanted_trinket",
    ("imported", "luxury"): "alindra_star_chart foreign_cultural_goods imported_spices",
    ("weapons", "imported", "luxury"): "dravik_ceremonial_blade",
    ("imported",): "brannock_mining_tool smuggled_goods",
    ("crafting_material", "imported"): "purified_hollow_materials rare_crafting_reagents",
    ("crafting_material",): "alchemical_reagents crystal_flask tainted_hollow_materials",
    (): "ashmark_intelligence_report forged_documents ink_quill poison_contact",
}


def test_stocked_items_carry_their_economic_tags() -> None:
    pools = json.loads(pack_file("inventory_pools.json").read_text())
    items = {row["id"]: row for row in json.loads(pack_file("items.json").read_text())}
    named_tags = {identity: set(tags) for tags, identities in STOCK_TAGS.items() for identity in identities.split()}
    stocked = set()
    for pool in pools:
        stocked.update(pool["tier_1_items"])
        stocked.update(row["item_id"] for tier in ("tier_2_items", "tier_3_items") for row in pool[tier])
    assert stocked
    for identity in sorted(stocked):
        item = items[identity]
        expected = named_tags.get(identity)
        if expected is None:
            expected = {
                "weapon": {"weapons"},
                "armor": {"armor"},
                "shield": {"armor"},
            }[item["type"]]
        assert set(item.get("economic_tags", ())) == expected, identity


MERCHANT_REGIONS = {"greyvale", "sunward_coast"}


@pytest.mark.parametrize(
    "identity, regions, seasons, during, days, multipliers",
    [
        (
            "bandit_activity",
            MERCHANT_REGIONS,
            None,
            None,
            (14, 14, 3),
            {"travel": 1.4, "weapons": 1.3, "armor": 1.3, "imported": 1.5},
        ),
        (
            "trade_route_disrupted",
            MERCHANT_REGIONS,
            None,
            "bandit_activity",
            (3, 7, 5),
            {"imported": 1.8, "luxury": 1.5, "crafting_material": 1.3},
        ),
        ("disease_outbreak", MERCHANT_REGIONS, None, None, (7, 14, 7), {"healing": 1.7, "divine": 1.3, "food": 1.2}),
        (
            "religious_pilgrimage",
            {"sunward_coast"},
            None,
            None,
            (7, 14, 3),
            {"divine": 1.5, "food": 1.2, "healing": 1.1},
        ),
        ("bumper_harvest", {"greyvale"}, ["autumn"], None, (14, 14, 7), {"food": 0.7, "crafting_material": 0.85}),
        (
            "successful_mining_operation",
            {"sunward_coast"},
            None,
            None,
            (14, 28, 7),
            {"weapons": 0.85, "armor": 0.85, "crafting_material": 0.7},
        ),
        ("festival", MERCHANT_REGIONS, None, None, (1, 3, 2), {"food": 0.85, "luxury": 0.9, "divine": 1.2}),
    ],
)
def test_standard_market_events_have_the_authored_effects(
    identity, regions, seasons, during, days, multipliers
) -> None:
    events = {row["id"]: row for row in json.loads(pack_file("events.json").read_text())}
    assert identity in events, identity
    row = events[identity]
    assert row["type"] == "economic"
    assert "retired" not in row
    market = row["market"]
    assert 0 < market["daily_chance"] < 1, identity
    assert set(market["regions"]) == regions
    assert market.get("seasons") == seasons
    assert market.get("during") == during
    assert (market["active_min_days"], market["active_max_days"], market["recovery_days"]) == days
    assert market["multipliers"] == multipliers
