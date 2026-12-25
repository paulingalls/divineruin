# proof-family: merchant-sales
"""Worker-produced market prices through the registered merchant tools."""

import json
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from acceptance._world_loop_harness import STEP, Child, Harness
from acceptance.market_loop_fixtures import CRAGS, FIRST, JOB, advance, dawn, market, publish, start
from acceptance.market_loop_fixtures import authored_release as authored_release
from acceptance.market_loop_fixtures import loop as loop
from acceptance.merchant_harness import (
    EBB,
    EXCHANGE,
    PIP,
    SUPPLY_HOUSE,
    SUPPLY_LANE,
    SWORD,
    fund_merchant,
    merchant_row,
    merchant_session,
    rows,
    stock,
)
from acceptance.release_snapshot_fixtures import apply, replace_row
from acceptance.test_buy_from_merchant import result, snapshot
from acceptance.test_consignment import consign
from acceptance.test_fence_sale import FENCE, MARKS, STALL, marked_selectors, sale_state
from acceptance.test_traveling_merchant import TRAVELER, visit_morning
from acceptance.test_traveling_merchant_rumors import BELL
from quest_fixtures import stored_quest_progress

import db
from db_mutations import set_player_quest

FEN = "fixture_fen"
AID = "fixture_aid_stall"
POTION = "healing_potion"
ROPE = "rope_hemp"
RATIONS = "rations_basic"
BEDROLL = "bedroll"
HOLY_WATER = "holy_water"
SHIELD = "shield_iron"
Clock = Callable[[int | datetime], None]


def spoken_event(name: str, phase: str = "active") -> dict[str, str]:
    return {
        "name": name,
        "phase": phase,
        "line": "The carts have stopped." if phase == "active" else "The carts are rolling again.",
    }


async def before_dawn(loop: Harness, day: int = 1) -> tuple[Child, datetime]:
    prior = dawn(day) - STEP
    await loop.seed(prior, JOB)
    return await start(loop, prior), prior


async def test_disease_prices_and_stale_purchase(
    loop: Harness, authored_release: Path, set_aethos_clock: Clock
) -> None:
    replace_row(authored_release, "locations", EXCHANGE, region=CRAGS)
    replace_row(authored_release, "inventory_pools", "fixture_exchange_stock", tier_1_items=[POTION])
    replace_row(authored_release, "inventory_pools", "fixture_aid_stock", tier_1_items=[ROPE])
    await publish(
        loop,
        authored_release,
        market("disease", once=True, multipliers={"healing": 1.7}),
        market("armory_glut", once=True, multipliers={"weapons": 0.6}),
    )
    release = await db.pin_content_release()
    assert release is not None
    replace_row(authored_release, "items", POTION, economic_tags=["divine"])
    assert await apply(loop.dsn) != release

    child, prior = await before_dawn(loop)
    set_aethos_clock(FIRST)
    async with merchant_session(location=AID, npc=FEN, held=0, gold=50) as trade:
        await fund_merchant(FEN, 800, current_inventory={POTION: 8})
        old = result(await trade.purchase(POTION, FEN, 1))
        assert old["total_price_sp"] == 50
        before = await snapshot(trade, FEN)
        await advance(child, prior, FIRST)
        active = [spoken_event("Disease")]
        assert result(await trade.browse(FEN))["market"] == active
        potion = result(await trade.browse(FEN, "Healing Potion"))
        assert potion["item_id"] == POTION and potion["market"] == active
        rope = result(await trade.browse(FEN, "Hemp Rope"))
        assert rope["item_id"] == ROPE and "market" not in rope
        rope_quote = result(await trade.purchase(ROPE, FEN, 1))
        assert (rope_quote["status"], rope_quote["item_id"]) == ("offer", ROPE) and "market" not in rope_quote
        refreshed = result(await trade.purchase(POTION, FEN, 1, old["offer_id"]))
        assert (refreshed["status"], refreshed["total_price_sp"]) == ("offer", 85)
        assert refreshed["offer_id"] != old["offer_id"]
        assert refreshed["market"] == active
        assert await snapshot(trade, FEN) == before

        async with merchant_session(location=EXCHANGE, npc=EBB, held=0, gold=50) as remote:
            remote_quote = result(await remote.purchase(POTION, EBB, 1))
            assert (remote_quote["status"], remote_quote["item_id"], remote_quote["total_price_sp"]) == (
                "offer",
                POTION,
                50,
            )
            assert "market" not in remote_quote

        bought = result(await trade.purchase(POTION, FEN, 1, refreshed["offer_id"]))
        assert (bought["status"], bought["total_price_sp"]) == ("purchased", 85)
        merchant, player, sinks, _ = await snapshot(trade, FEN)
        assert merchant[0]["current_inventory"][POTION] == 7
        assert merchant[0]["current_gold_sp"] == 885
        assert player[0]["gold"] == 41.5 and player[1][POTION, False]["quantity"] == 1
        assert [sink["amount_sp"] for sink in sinks] == [85]
        sold = result(await trade.sell(POTION, FEN, 1))
        assert (sold["status"], sold["total_price_sp"]) == ("sold", 25)
        assert "market" not in sold

        await advance(child, FIRST, dawn(4))
        set_aethos_clock(dawn(4))
        old = result(await trade.purchase(POTION, FEN, 1))
        assert (old["status"], old["total_price_sp"]) == ("offer", 85)
        assert old["market"] == [spoken_event("Disease", "recovering")]
        for day, price in ((5, 68), (6, 50)):
            await advance(child, dawn(day - 1), dawn(day))
            set_aethos_clock(dawn(day))
            overview = result(await trade.browse(FEN))
            before = await snapshot(trade, FEN)
            refreshed = result(await trade.purchase(POTION, FEN, 1, old["offer_id"]))
            assert (refreshed["status"], refreshed["total_price_sp"]) == ("offer", price)
            if day == 5:
                assert overview["market"] == refreshed["market"] == [spoken_event("Disease", "recovering")]
            else:
                assert "market" not in overview and "market" not in refreshed
            assert await snapshot(trade, FEN) == before
            old = refreshed
        assert result(await trade.purchase(POTION, FEN, 1, refreshed["offer_id"]))["status"] == "purchased"
        await advance(child, dawn(6), dawn(7))
        set_aethos_clock(dawn(7))
        assert result(await trade.purchase(POTION, FEN, 1))["total_price_sp"] == 50


async def test_stacking_strongest_tag_and_recovery(
    loop: Harness, authored_release: Path, set_aethos_clock: Clock
) -> None:
    replace_row(authored_release, "items", POTION, value_base=25)
    replace_row(authored_release, "items", HOLY_WATER, economic_tags=["divine", "anti-hollow"])
    replace_row(authored_release, "items", BEDROLL, economic_tags=["imported", "luxury"])
    await publish(
        loop,
        authored_release,
        market("incursion", once=True, multipliers={"anti-hollow": 2, "divine": 1.4, "healing": 1.5}),
        market("refugees", once=True, multipliers={"healing": 1.3, "food": 1.5}),
        market("caravan_surplus", once=True, multipliers={"travel": 0.6, "imported": 0.6, "luxury": 0.9}),
    )
    assert await db.pin_content_release() is not None
    child, prior = await before_dawn(loop)
    set_aethos_clock(FIRST)
    async with (
        merchant_session(location=AID, npc=FEN, held=0, disposition="friendly", gold=100) as fen,
        merchant_session(location=SUPPLY_LANE, npc=PIP, held=0, gold=100) as pip,
    ):
        await fund_merchant(FEN, 800, current_inventory={POTION: 8, HOLY_WATER: 8})
        await advance(child, prior, FIRST)
        assert result(await fen.purchase(POTION, FEN, 1))["total_price_sp"] == 44
        assert result(await pip.purchase(BEDROLL, PIP, 10))["total_price_sp"] == 6

    async with (
        merchant_session(location=AID, npc=FEN, held=0, gold=100) as fen,
        merchant_session(location=SUPPLY_LANE, npc=PIP, held=0, gold=100) as pip,
    ):
        await fund_merchant(FEN, 800, current_inventory={HOLY_WATER: 8})
        assert result(await fen.browse(FEN))["market"] == [spoken_event("Incursion"), spoken_event("Refugees")]
        for day, holy, food, rope in ((1, 150, 30, 6), (4, 150, 30, 6), (5, 113, 25, 8), (6, 75, 20, 10)):
            if day != 1:
                await advance(child, prior, dawn(day))
            prior = dawn(day)
            set_aethos_clock(prior)
            assert result(await fen.purchase(HOLY_WATER, FEN, 1))["total_price_sp"] == holy
            assert result(await pip.purchase(RATIONS, PIP, 4))["total_price_sp"] == food
            assert result(await pip.purchase(ROPE, PIP, 1))["total_price_sp"] == rope


async def test_purchase_bounds_and_cart_charge(loop: Harness, authored_release: Path, set_aethos_clock: Clock) -> None:
    replace_row(authored_release, "locations", SUPPLY_LANE, personality="frontier")
    replace_row(authored_release, "locations", SUPPLY_HOUSE, region=CRAGS)
    replace_row(authored_release, "items", BEDROLL, economic_tags=["armor", "luxury"])
    quest, _, stage, notes = BELL
    replace_row(authored_release, "items", notes, economic_tags=["anti-hollow"])
    await publish(
        loop,
        authored_release,
        market("road_glut", once=True, multipliers={"travel": 0.5, "food": 2.5}),
        market("cart_shortage", once=True, regions=[CRAGS], multipliers={"food": 2.8}),
        market("notes_shortage", once=True, regions=[CRAGS], multipliers={"anti-hollow": 2}),
        market("second_glut", once=True, multipliers={"travel": 0.5}),
        market("faded_shortage", once=True, multipliers={"armor": 3}),
        market("luxury_glut", once=True, multipliers={"luxury": 0.5}),
    )
    assert await db.pin_content_release() is not None
    child, prior = await before_dawn(loop, 7)
    await advance(child, prior, dawn(7))
    set_aethos_clock(visit_morning(6))
    async with merchant_session(location=SUPPLY_LANE, npc=PIP, held=0) as pip:
        future = result(await pip.browse(PIP))
        assert future["npc_id"] == PIP and "market" not in future

    set_aethos_clock(visit_morning(7))
    async with merchant_session(location=SUPPLY_LANE, npc=PIP, held=0, disposition="unfriendly") as pip:
        assert result(await pip.browse(PIP))["market"] == [
            spoken_event(name) for name in ("Faded Shortage", "Luxury Glut", "Road Glut", "Second Glut")
        ]
        assert result(await pip.purchase(ROPE, PIP, 1))["total_price_sp"] == 5
        assert result(await pip.purchase(RATIONS, PIP, 1))["total_price_sp"] == 15
        assert result(await pip.purchase(BEDROLL, PIP, 10))["total_price_sp"] == 21

    for disposition, premium in (("neutral", 1), ("unfriendly", 0)):
        async with merchant_session(
            location=SUPPLY_HOUSE, npc=TRAVELER, held=0, disposition=disposition, gold=Decimal("1.5")
        ) as cart:
            await set_player_quest(cart.player_id, quest, await stored_quest_progress(quest, stage))
            overview = result(await cart.browse(TRAVELER))
            assert overview["market"] == [spoken_event("Cart Shortage"), spoken_event("Notes Shortage")]
            (rumor,) = overview["rumors"]
            named = result(await cart.browse(TRAVELER, rumor["name"]))
            assert named["item_id"] == notes and named["market"] == [spoken_event("Notes Shortage")]
            before, *_ = await snapshot(cart, TRAVELER)
            offer = result(await cart.purchase(RATIONS, TRAVELER, 1))
            assert (offer["status"], offer.get("total_price_sp")) == ("offer", 15)
            bought = result(await cart.purchase(RATIONS, TRAVELER, 1, offer["offer_id"]))
            assert (bought["status"], bought["total_price_sp"]) == ("purchased", 15)
            merchant, player, sinks, _ = await snapshot(cart, TRAVELER)
            assert merchant[0]["current_gold_sp"] == before[0]["current_gold_sp"] + 15
            assert merchant[0]["current_inventory"] == before[0]["current_inventory"]
            assert player[0]["gold"] == 0 and player[1][RATIONS, False]["quantity"] == 1
            (sink,) = sinks
            assert sink["amount_sp"] == 15 and json.loads(sink["context"]) == {
                "location_id": SUPPLY_HOUSE,
                "npc_id": TRAVELER,
                "premium_sp": premium,
                "quantity": 1,
            }


async def test_surplus_resale(loop: Harness, authored_release: Path, set_aethos_clock: Clock) -> None:
    await publish(loop, authored_release, market("caravan_glut", once=True, multipliers={"travel": 0.85}))
    assert await db.pin_content_release() is not None
    child, prior = await before_dawn(loop)
    await advance(child, prior, FIRST)
    set_aethos_clock(FIRST)
    async with merchant_session(location=SUPPLY_LANE, npc=PIP, held=0, disposition="trusted") as trade:
        await fund_merchant(PIP, 80)
        bedrolls = result(await trade.purchase(BEDROLL, PIP, 2))
        bought = result(await trade.purchase(BEDROLL, PIP, 2, bedrolls["offer_id"]))
        assert bought["total_price_sp"] == 1
        before = await snapshot(trade, PIP)
        assert before[1][0]["gold"] == 6.9
        for quantity in (2, 1, 1):
            sale = await trade.sell(BEDROLL, PIP, quantity)
            assert sale.is_error and "worth less than a silver" in sale.output
            assert await snapshot(trade, PIP) == before
        assert before[1][1][BEDROLL, False]["quantity"] == 2

        ropes = result(await trade.purchase(ROPE, PIP, 2))
        bought = result(await trade.purchase(ROPE, PIP, 2, ropes["offer_id"]))
        assert bought["total_price_sp"] == 14
        sold = result(await trade.sell(ROPE, PIP, 2))
        assert sold["total_price_sp"] == 10
        assert sold["market"] == [spoken_event("Caravan Glut")]
        merchant, player, sinks, _ = await snapshot(trade, PIP)
        assert merchant[0]["current_gold_sp"] == 85
        assert merchant[0]["buyback_history"] == {ROPE: 2}
        assert player[0]["gold"] == 6.5 and (ROPE, False) not in player[1]
        assert [sink["amount_sp"] for sink in sinks] == [1, 14]


async def test_exact_recovery_sale(loop: Harness, authored_release: Path, set_aethos_clock: Clock) -> None:
    replace_row(authored_release, "items", BEDROLL, economic_tags=["imported", "luxury"])
    replace_row(authored_release, "items", "waterskin", value_base=10, economic_tags=["imported", "luxury"])
    replace_row(authored_release, "items", "backpack", value_base=10, economic_tags=["travel", "luxury"])
    await publish(
        loop,
        authored_release,
        market("armor_glut", once=True, recovery_days=3, multipliers={"armor": 0.5, "imported": 0.5}),
        market("road_glut", once=True, multipliers={"travel": 0.95}),
        market("luxury_demand", once=True, multipliers={"luxury": 2}),
    )
    assert await db.pin_content_release() is not None
    child, prior = await before_dawn(loop)
    await advance(child, prior, FIRST)
    set_aethos_clock(FIRST)
    async with merchant_session(location=SUPPLY_LANE, npc=PIP, item=ROPE, held=1) as trade:
        await fund_merchant(PIP, 80)
        await stock(trade.player_id, "waterskin", 1)
        await stock(trade.player_id, "backpack", 1)
        assert result(await trade.sell(ROPE, PIP, 1))["total_price_sp"] == 4
        assert result(await trade.sell("waterskin", PIP, 1))["total_price_sp"] == 5
        sold = result(await trade.sell("backpack", PIP, 1))
        assert (sold["status"], sold["total_price_sp"]) == ("sold", 5)
        assert sold["market"] == [spoken_event("Road Glut")]

    async with merchant_session(location=SUPPLY_LANE, npc=PIP, held=0, disposition="trusted") as trade:
        offer = result(await trade.purchase(BEDROLL, PIP, 3))
        bought = result(await trade.purchase(BEDROLL, PIP, 3, offer["offer_id"]))
        assert bought["total_price_sp"] == 2
        refused = await trade.sell(BEDROLL, PIP, 3)
        assert refused.is_error and "worth less than a silver" in refused.output

    await advance(child, FIRST, dawn(5))
    set_aethos_clock(dawn(5))
    async with merchant_session(location=EXCHANGE, npc=EBB, item=SHIELD, held=1) as trade:
        await fund_merchant(EBB, 100)
        sold = result(await trade.sell(SHIELD, EBB, 1))
        assert sold["total_price_sp"] == 40
        merchant, player, _, _ = await snapshot(trade, EBB)
        assert merchant[0]["current_gold_sp"] == 60 and merchant[0]["buyback_history"] == {SHIELD: 1}
        assert player[0]["gold"] == 11 and (SHIELD, False) not in player[1]


async def test_fence_requotes_but_placed_consignment_keeps_terms(
    loop: Harness, authored_release: Path, set_aethos_clock: Clock, rolls
) -> None:
    replace_row(authored_release, "items", SWORD, economic_tags=["weapons", "luxury"])
    await publish(
        loop,
        authored_release,
        market("armory_glut", once=True, multipliers={"weapons": 0.6}),
        market("luxury_demand", once=True, multipliers={"luxury": 1.01}),
    )
    assert await db.pin_content_release() is not None
    child, prior = await before_dawn(loop)
    set_aethos_clock(FIRST)
    async with (
        merchant_session(location=STALL, npc=FENCE, held=0) as fence,
        merchant_session(location=SUPPLY_LANE, npc=PIP, disposition="friendly") as pip,
    ):
        selectors = await marked_selectors(fence.command, fence.player_id, SWORD, 2, marks=MARKS)
        await fund_merchant(FENCE, 100)
        await fund_merchant(PIP, 13)
        with rolls({4: 1}):
            placed = await consign(pip)
        entry_id = placed["consignment_id"]
        assert placed["full_price_sp"] == 55
        assert (await rows(pip.player_id))[1][SWORD, False]["quantity"] == 1

        initial = result(await fence.sell(selectors[""], FENCE, 1))
        assert initial["quoted_total_price_sp"] == 25 and "market" not in initial
        (old,) = initial["options"]
        for day, price in ((1, 15), (5, 20)):
            await advance(child, prior, dawn(day))
            prior = dawn(day)
            set_aethos_clock(prior)
            result(await fence.browse(FENCE))
            before = await sale_state(fence.player_id, FENCE)
            before_checkout = await snapshot(fence, FENCE)
            offer = result(await fence.sell(selectors[""], FENCE, 1, old["offer_id"]))
            assert (offer["status"], offer.get("quoted_total_price_sp")) == ("offer", price)
            assert offer["market"] == [spoken_event("Armory Glut", "active" if day == 1 else "recovering")]
            (new,) = offer["options"]
            assert new["total_price_sp"] == price
            assert new["offer_id"] != old["offer_id"]
            assert await sale_state(fence.player_id, FENCE) == before
            assert await snapshot(fence, FENCE) == before_checkout
            if day == 1:
                fresh = result(await pip.sell(SWORD, PIP, 1))
                assert fresh["quoted_total_price_sp"] == 33
                assert fresh["market"] == [spoken_event("Armory Glut")]
                (entry,) = result(await pip.ledger(PIP))["entries"]
                assert (entry["consignment_id"], entry["amount_sp"]) == (entry_id, 49.5)
                set_aethos_clock(dawn(2))
                assert result(await pip.collect(PIP, entry_id))["status"] == "collected"
                assert (await rows(pip.player_id))[0]["gold"] == 11.95
            old = new
        before_merchant = await merchant_row(FENCE)
        assert before_merchant is not None
        sold = result(await fence.sell(selectors[""], FENCE, 1, old["offer_id"]))
        assert (sold["status"], sold["total_price_sp"]) == ("sold", 20)
        assert sold["market"] == [spoken_event("Armory Glut", "recovering")]
        merchant, player, sinks, _ = await snapshot(fence, FENCE)
        assert merchant[0]["buyback_history"] == {SWORD: 1}
        assert merchant[0]["current_gold_sp"] == before_merchant[0]["current_gold_sp"] - 20
        _, inventory, _, _ = await sale_state(fence.player_id, FENCE)
        assert [item["slot_info"]["quantity"] for item in inventory["inventory"] if item["stolen_from"] == ""] == [1]
        assert player[0]["gold"] == 9 and not sinks
