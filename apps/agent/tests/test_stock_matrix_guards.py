import json

import pytest
from pack_files import pack_file

from economy_pricing import parse_economy_pricing
from inventory_pools import InventoryPoolTier2, InventoryPoolTier3
from stock_matrix import stock_quantity, tier_3_chance, tier_3_limit

PRICING = pack_file("pricing.json")


def test_stock_probability_bonus_requires_basis_point_precision():
    pricing = json.loads(PRICING.read_text())[0]
    pricing["stock_modifiers"]["prosperous"]["tier_3_chance_bonus"] = 0.12345
    with pytest.raises(ValueError, match=r"prosperous.tier_3_chance_bonus must have at most 4 decimal places"):
        parse_economy_pricing(pricing)


@pytest.fixture(scope="module")
def pricing() -> dict:
    return parse_economy_pricing(json.loads(PRICING.read_text())[0])


ENTRY = InventoryPoolTier2(item_id="spear_common", quantity_by_settlement={"hamlet": [0, 3], "city": [0, 3]})
UNIQUE = InventoryPoolTier3(item_id="spear_common", settlements=["city"], presence_chance=0.25, restock_check="daily")


@pytest.mark.parametrize("rolled", [-1, 4, 1.5, 1.0, True])
def test_stock_rejects_invalid_roll(rolled, pricing):
    with pytest.raises(ValueError, match="rolled"):
        stock_quantity(ENTRY, "city", ["scholarly"], rolled, pool_id="general_supplies", pricing=pricing)


@pytest.mark.parametrize(
    "size,traits,diagnostic",
    [
        ("metropolis", ["scholarly"], "metropolis"),
        ("city", ["scholarly", "isolated"], "isolated"),
        ("hamlet", ["struggling", "cursed"], "cursed"),
        ("city", [], "personality"),
    ],
)
def test_stock_rejects_invalid_settlement(size, traits, diagnostic, pricing):
    with pytest.raises(ValueError, match=diagnostic):
        stock_quantity(ENTRY, size, traits, 1, pool_id="general_supplies", pricing=pricing)
    with pytest.raises(ValueError, match=diagnostic):
        tier_3_chance(UNIQUE, size, traits, pricing=pricing)
    with pytest.raises(ValueError, match=diagnostic):
        tier_3_limit(size, traits, 4, pricing=pricing)


def test_military_stock_rejects_unmapped_pool(pricing):
    with pytest.raises(ValueError, match="missing_pool"):
        stock_quantity(ENTRY, "city", ["military"], 1, pool_id="missing_pool", pricing=pricing)
