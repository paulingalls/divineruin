# proof-family: merchant-sales
"""Authored Kindra fencing and Builder's Bond contracts."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from acceptance.merchant_harness import fund_merchant, merchant_session
from acceptance.test_fence_sale import marked_selectors, sale_state, unnoticed_fence_sale

import db
from attribute_increase_persistence import patch_player
from session_data import CompanionState

pytestmark = pytest.mark.pack_acceptance

FENCE = "dockside_fence_nella"
DOCKS = "accord_dockside"
MARKS = ("thornwatch", "accord_guild")
FENCE_CLAUSE = "kindra_fence_prices"


async def honest_hustle(world: SimpleNamespace, patron: str, archetype: str, unit: int, clause: str | None) -> None:
    item = "arrows_flaming"
    async with merchant_session(location=DOCKS, npc=FENCE, item=item, held=0) as sale:
        await patch_player(
            sale.player_id,
            {"class": archetype, "divine_favor": {"patron": patron, "level": 40, "max": 100}},
            conn=world.pool,
        )
        selectors = await marked_selectors(sale.command, sale.player_id, item, 2, marks=MARKS)
        await fund_merchant(FENCE, 450)
        before = await sale_state(sale.player_id, FENCE)
        selector = selectors["thornwatch"]
        offer = json.loads((await sale.sell(selector, FENCE, 2)).output)
        (option,) = offer["options"]
        assert offer["status"] == "offer" and await sale_state(sale.player_id, FENCE) == before
        sold = json.loads((await sale.sell(selector, FENCE, 2, option["offer_id"])).output)
        (player, _), inventory, merchant, _ = await sale_state(sale.player_id, FENCE)
        assert sold["status"] == "sold" and merchant
        assert (
            sold["unit_price_sp"],
            sold["total_price_sp"],
            sold.get("synergy_clause_id"),
            player["gold"],
            merchant[0]["current_gold_sp"],
        ) == (unit, unit * 2, clause, 7 + unit * 2 / 10, 450 - unit * 2)
        assert ("synergy_clause_id" in sold) == ("synergy_clause_id" in offer) == (clause is not None)
        assert (offer["quoted_total_price_sp"], offer.get("synergy_clause_id")) == (unit * 2, clause)
        assert (option["kind"], option["total_price_sp"], option["quantity"]) == ("full", unit * 2, 2)
        assert inventory["inventory"] == [
            stack for stack in before[1]["inventory"] if stack["stolen_from"] != "thornwatch"
        ]
        if clause:
            corpus_path = Path(__file__).resolve().parents[4] / "packages/shared/fixtures/god_profiles.json"
            profile = json.loads((await sale.command("query_info", kind="patron")).output)
            assert profile["synergy"] == json.loads(corpus_path.read_text())["honest_hustle"]


ELIGIBLE = ("kindra", "rogue", 7, FENCE_CLAUSE)
SCENARIOS = {FENCE_CLAUSE: ("sale_pricing:fence_quote", honest_hustle, [ELIGIBLE])}


@pytest.mark.parametrize(
    "patron,archetype,unit,clause",
    [ELIGIBLE, ("kaelen", "rogue", 6, None), ("kindra", "warrior", 6, None)],
)
async def test_honest_hustle(reset_db_pool: str, patron: str, archetype: str, unit: int, clause: str | None) -> None:
    await honest_hustle(SimpleNamespace(pool=await db.get_pool()), patron, archetype, unit, clause)


async def test_builders_bond_matches_live_deception(reset_db_pool: str) -> None:
    await unnoticed_fence_sale(
        DOCKS, FENCE, MARKS, patron="kindra", companion=CompanionState(id="companion_kael", name="Kael"), bonus=1
    )
