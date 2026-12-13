import json
import re
from copy import deepcopy

import pytest
from test_sale_pricing import ROOT, authored, catalog_rows

from inventory_pools import parse_inventory_pools

CASES = json.loads((ROOT / "packages/shared/fixtures/inventory-pool-cases.json").read_text())


@pytest.mark.parametrize(
    "case",
    [
        case
        for case in CASES["malformed"]
        if case["value"]
        in (
            "missing_item",
            "rations_basic",
            "crystal_flask",
            "healing_potion_minor",
            [2, 1],
            ["unknown_item_type"],
            ["unknown_rarity"],
        )
    ],
)
def test_pool_parser_refuses_malformed_entry(case):
    pools = authored("inventory_pools.json")
    fixture_pool = {
        "weapons_armor_quality": "fixture_quality_stock",
        "black_market": "fixture_hidden_stock",
        "alchemical_supplies_common": "fixture_quality_stock",
    }.get(case["pool"], case["pool"])
    source = deepcopy(next(row for row in pools if row["id"] == fixture_pool))
    if case["pool"] == "alchemical_supplies_common":
        source["tier_1_items"] = ["crystal_flask", "healing_potion_minor"]
    target = source
    *parents, field = case["path"]
    for key in parents:
        target = target[key]
    if case["remove"]:
        del target[field]
    else:
        target[field] = case["value"]
    diagnostic = f"inventory_pools[{source['id']}]{case['diagnostic']}"
    with pytest.raises(ValueError, match=re.escape(diagnostic)):
        parse_inventory_pools(catalog_rows([source]), catalog_rows(authored("items.json")))


def test_pool_parser_refuses_empty_item_catalog():
    with pytest.raises(ValueError, match="items produced no rows"):
        parse_inventory_pools(catalog_rows(authored("inventory_pools.json")), [])
