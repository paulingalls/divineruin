"""The REST quote and Python charge must agree despite the language boundary."""

import json
from unittest.mock import AsyncMock, patch

import pytest
from pack_files import pack_file

import durability
import pricing_queries
import workspace as ws
from economy_pricing import parse_economy_pricing

_CONTENT = pack_file("pricing.json")


def _economy_row() -> dict:
    rows = json.loads(_CONTENT.read_text())
    return next(r for r in rows if r["id"] == "economy")


class TestGetEconomyPricing:
    @pytest.mark.asyncio
    async def test_returns_cached_row_without_db(self):
        eco = _economy_row()
        with (
            patch("pricing_queries.db._cache_get", new=AsyncMock(return_value=json.dumps(eco))),
            patch("pricing_queries.db.get_pool", new=AsyncMock()) as pool,
        ):
            assert await pricing_queries.get_economy_pricing() == eco
            pool.assert_not_awaited()  # cache hit short-circuits the pool

    @pytest.mark.asyncio
    async def test_fetches_and_caches_on_miss(self):
        eco = _economy_row()
        pool = AsyncMock()
        pool.fetchrow = AsyncMock(return_value={"data": json.dumps(eco)})
        with (
            patch("pricing_queries.db._cache_get", new=AsyncMock(return_value=None)),
            patch("pricing_queries.db.get_pool", new=AsyncMock(return_value=pool)),
            patch("pricing_queries.db._cache_set", new=AsyncMock()) as cache_set,
        ):
            assert await pricing_queries.get_economy_pricing() == eco
            cache_set.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_fails_loud_when_row_missing(self):
        pool = AsyncMock()
        pool.fetchrow = AsyncMock(return_value=None)
        with (
            patch("pricing_queries.db._cache_get", new=AsyncMock(return_value=None)),
            patch("pricing_queries.db.get_pool", new=AsyncMock(return_value=pool)),
        ):
            with pytest.raises(RuntimeError):
                await pricing_queries.get_economy_pricing()

    def test_python_charge_matches_ts_quote_values(self):
        eco = _economy_row()
        costs = eco["repair_cost_sp"]
        mults = eco["disposition_multipliers"]

        def charge_sp(rarity: str, disposition: str) -> int:
            base = durability.calculate_repair_cost(rarity, cost_table=costs)
            return ws.compute_rental_price(base, disposition, multipliers=mults).price_sp

        assert charge_sp("common", "neutral") == 2
        assert charge_sp("rare", "neutral") == 50
        assert charge_sp("legendary", "neutral") == 200
        assert charge_sp("uncommon", "friendly") == 8
        assert charge_sp("common", "trusted") == 1
        assert eco["silver_per_gold"] == 10


def test_authored_sale_pricing():
    row = _economy_row()
    assert row["sale_rate"] == 0.5
    assert row["crafted_sale_rate"] == 0.8
    assert row["sale_disposition_multipliers"] == {
        "unfriendly": 0.9,
        "neutral": 1.0,
        "friendly": 1.1,
        "trusted": 1.2,
    }


@pytest.mark.parametrize(
    "field, value, diagnostic",
    [
        ("sale_rate", 0.12345, "sale_rate must have at most 4 decimal places"),
        ("neutral", 1.0001, r"neutral \* sale_rate must have at most 4 decimal places"),
        ("friendly", 0.12345, "friendly must have at most 4 decimal places"),
    ],
)
def test_pricing_precision_policy(field, value, diagnostic):
    row = _economy_row()
    if field == "neutral":
        row["sale_disposition_multipliers"][field] = value
    elif field == "friendly":
        row["disposition_multipliers"][field] = value
    else:
        row[field] = value
    with pytest.raises(ValueError, match=diagnostic):
        parse_economy_pricing(row)


PURCHASE_RATES = {"hostile": 1.2, "unfriendly": 1.1, "neutral": 1, "friendly": 0.9, "trusted": 0.8}


def test_accepts_authored_purchase_pricing() -> None:
    row = parse_economy_pricing(_economy_row())
    assert row["purchase_disposition_multipliers"] == PURCHASE_RATES
    assert row["purchase_frontier_multiplier"] == 1.25
