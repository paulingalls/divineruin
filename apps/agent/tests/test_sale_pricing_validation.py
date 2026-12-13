import re

import pytest
from test_sale_pricing import authored

from economy_pricing import parse_economy_pricing

pytestmark = pytest.mark.shipped_pack_pending


@pytest.mark.parametrize(
    "path,value",
    [
        ("merchant_gold_sp", None),
        ("merchant_gold_sp.city", []),
        ("merchant_gold_sp.city.exotic", "200"),
        ("merchant_gold_sp.city.exotic", True),
        ("merchant_gold_sp.city.exotic", 1.5),
        ("merchant_gold_sp.city.exotic", -1),
        ("merchant_gold_personality_multipliers", None),
        ("merchant_gold_personality_multipliers.military.arms", 0),
        ("merchant_gold_personality_multipliers.devout", float("inf")),
        ("merchant_gold_personality_multipliers.refuge", 0.12345),
    ],
)
def test_economy_parser_rejects_malformed_merchant_pricing(path, value):
    pricing = authored("pricing.json")[0]
    data = pricing
    *parents, field = path.split(".")
    for parent in parents:
        data = data[parent]
    data[field] = value
    with pytest.raises(ValueError, match=re.escape(path if value == 0.12345 else "/" + path.replace(".", "/"))):
        parse_economy_pricing(pricing)


@pytest.mark.parametrize(
    "path,missing",
    [
        ("merchant_gold_sp", "town"),
        ("merchant_gold_sp.city", "black_market"),
        ("merchant_gold_personality_multipliers", "prosperous"),
        ("merchant_gold_personality_multipliers.military", "other"),
    ],
)
def test_economy_parser_requires_all_merchant_pricing_fields(path, missing):
    pricing = authored("pricing.json")[0]
    data = pricing
    for parent in path.split("."):
        data = data[parent]
    original = data.pop(missing)
    pointer = "/" + path.replace(".", "/")
    with pytest.raises(ValueError, match=re.escape(f"{pointer}/{missing}:")):
        parse_economy_pricing(pricing)
    data[missing] = original
    data["unknown"] = 1
    with pytest.raises(ValueError, match=re.escape(f"{pointer}/unknown:")):
        parse_economy_pricing(pricing)
