import asyncio
import json
from contextlib import AsyncExitStack
from functools import partial
from random import Random

import pytest
from acceptance.merchant_harness import (
    INN,
    MAREN,
    SWORD,
    SaleSession,
    catalog_override,
    fund_merchant,
    merchant_player_gold,
    merchant_row,
    merchant_session,
    rows,
    stock,
    wait_for_merchant_readers,
)
from acceptance.seeds import seed_gold
from livekit.agents import llm

import consignment
import db
import db_mutations
import db_mutations_merchant
import dice
import event_types as E
from merchant_agent import MerchantAgent

pytestmark = pytest.mark.shipped_pack_pending


def receipt_data(receipt: llm.FunctionCallOutput) -> dict:
    assert not receipt.is_error, receipt.output
    return json.loads(receipt.output)


async def consignment_offer(sale: SaleSession, quantity: int = 1) -> str:
    offer = receipt_data(await sale.sell(SWORD, MAREN, quantity))
    assert offer["status"] == "offer", offer
    return next(option["offer_id"] for option in offer["options"] if option["kind"] == "consignment")


async def consign(sale: SaleSession, quantity: int = 1) -> dict:
    response = receipt_data(await sale.sell(SWORD, MAREN, quantity, await consignment_offer(sale, quantity)))
    assert response["status"] == "consigned", response
    return response


@pytest.mark.parametrize(
    "cash,quantity,seed,offset", [(13, 1, 2, 1), (0, 1, 2, 1), (13, 2, 1, 2), (13, 2, 5, 3), (13, 2, 0, 4)]
)
async def test_confirmed_consignment(
    reset_db_pool: str, monkeypatch: pytest.MonkeyPatch, cash: int, quantity: int, seed: int, offset: int
) -> None:
    monkeypatch.setattr(consignment, "roll", partial(dice.roll, rng=Random(seed)))
    async with (
        merchant_session(npc=MAREN, location=INN, disposition="friendly", held=quantity) as sale,
        catalog_override(SWORD, value_base=90),
    ):
        await fund_merchant(MAREN, cash)
        result = await consign(sale, quantity)
        state, *_ = await merchant_row(MAREN) or ({},)
        assert state["current_gold_sp"] == cash
        assert state["buyback_history"] == {SWORD: quantity}
        assert state["consigned_items"] == [
            {
                "consignment_id": result["consignment_id"],
                "consignor_id": sale.player_id,
                "item_id": SWORD,
                "quantity": quantity,
                "sale_day": result["sale_day"],
                "full_price_sp": 50 * quantity,
            }
        ]
        assert result["sale_day"] - state["last_restock_day"] == result["days_until_sale"] == offset
        player, inventory = await rows(sale.player_id)
        assert (player["gold"], inventory) == (7, {})
        ((packet, snapshot),) = sale.publications
        assert packet["type"] == E.INVENTORY_UPDATED
        assert packet["player_id"] == sale.player_id
        assert packet["inventory"] == []
        assert packet["inventory_revision"] == str(player["inventory_revision"])
        assert snapshot == (player, inventory)


@pytest.mark.parametrize("seed,offset", [(2, 1), (1, 2), (5, 3), (0, 4)])
async def test_wait_for_sale_dawn_and_collect_exactly_once(
    reset_db_pool: str, monkeypatch: pytest.MonkeyPatch, seed: int, offset: int
) -> None:
    day = 8
    monkeypatch.setattr(db_mutations_merchant, "aethos_today", lambda: day)
    monkeypatch.setattr(consignment, "roll", partial(dice.roll, rng=Random(seed)))
    async with merchant_session(npc=MAREN, location=INN, disposition="friendly", held=1, guest=True) as sale:
        pool = await db.get_pool()
        await seed_gold(pool, sale.player_id, 7.6)
        await fund_merchant(MAREN, 13, current_inventory={"healers_kit": 2})
        result = await consign(sale)
        entry_id = result["consignment_id"]
        sale_day = 8 + offset
        assert result["sale_day"] == sale_day
        placed, *_ = await merchant_row(MAREN) or ({},)
        before_gold = await merchant_player_gold(sale.player_id)
        for pending_day in range(8, sale_day):
            day = pending_day
            (pending,) = receipt_data(await sale.ledger(MAREN))["entries"]
            assert (pending["consignment_id"], pending["status"]) == (entry_id, "pending")
            assert (await sale.collect(MAREN, entry_id)).is_error
            assert await merchant_player_gold(sale.player_id) == before_gold
            state, *_ = await merchant_row(MAREN) or ({},)
            assert state["consigned_items"] == placed["consigned_items"]
        day = sale_day
        await db_mutations.set_npc_disposition(MAREN, sale.player_id, "unfriendly", "fixture", conn=pool)
        (entry,) = receipt_data(await sale.ledger(MAREN))["entries"]
        assert (entry["status"], entry["consignment_id"], entry["sale_day"], entry["amount_sp"]) == (
            "ready",
            entry_id,
            day,
            49.5,
        )
        ready, *_ = await merchant_row(MAREN) or ({},)
        assert receipt_data(await sale.collect(MAREN, entry_id))["status"] == "collected"
        assert (await sale.collect(MAREN, entry_id)).is_error
        after_gold = await merchant_player_gold(sale.player_id)
        assert str(after_gold) == "12.55"
        assert (await rows(sale.primary_id))[0]["gold"] == 7
        state, *_ = await merchant_row(MAREN) or ({},)
        assert state["consigned_items"] == []
        assert state["current_inventory"] == ready["current_inventory"]
        _, (packet, snapshot) = sale.publications
        assert (packet["type"], packet["currency"]) == (E.CURRENCY_GAINED, "gold")
        assert (packet["player_id"], packet["amount"], packet["new_balance"], packet["source"]) == (
            sale.player_id,
            float(after_gold - before_gold),
            float(after_gold),
            "consignment",
        )
        assert snapshot == await rows(sale.player_id)


@pytest.mark.parametrize(
    "read,late_days,offline",
    [("ledger", 0, False), ("owner_ledger", 0, False), ("collect", 0, False), ("sale", 0, False), ("ledger", 2, True)],
)
async def test_expiry_restores_inventory_once(
    reset_db_pool: str, monkeypatch: pytest.MonkeyPatch, read: str, late_days: int, offline: bool
) -> None:
    day = 8
    monkeypatch.setattr(db_mutations_merchant, "aethos_today", lambda: day)
    monkeypatch.setattr(consignment, "roll", partial(dice.roll, rng=Random(2)))
    async with (
        merchant_session(npc=MAREN, location=INN, disposition="friendly", held=2) as owner,
        merchant_session(npc=MAREN, location=INN, own_merchant=False, held=1) as visitor,
        AsyncExitStack() as reconnect,
    ):
        await fund_merchant(MAREN, 13, current_inventory={"healers_kit": 2})
        entry = await consign(owner, 2)
        assert entry["expiry_day"] == entry["sale_day"] + 7
        if read == "ledger":
            await stock(owner.player_id, SWORD, 1, equipped=True)
            await stock(owner.player_id, SWORD, 1, tainted=True)
            pool = await db.get_pool()
            await pool.execute(
                """UPDATE player_inventory SET data=data || '{"current_hits":1}' WHERE player_id=$1 AND NOT tainted""",
                owner.player_id,
            )
        if read == "sale":
            await stock(owner.player_id, SWORD, 1)
        visitor_before = await rows(visitor.player_id)
        before_player, before_inventory = await rows(owner.player_id)
        if offline:
            await owner.session.aclose()
        day = entry["expiry_day"] + late_days
        reader = visitor if read == "ledger" else owner
        previous_packets = len(reader.publications)
        came_back = [{"consignment_id": entry["consignment_id"], "item_id": SWORD, "quantity": 2}]
        if read == "ledger":
            assert receipt_data(await visitor.ledger(MAREN)) == {"npc_id": MAREN, "entries": []}
        elif read == "owner_ledger":
            assert receipt_data(await owner.ledger(MAREN)) == {"npc_id": MAREN, "entries": [], "returned": came_back}
        elif read == "collect":
            returned = receipt_data(await owner.collect(MAREN, entry["consignment_id"]))
            assert returned["status"] == "returned" and returned["returned"] == came_back
        else:
            offer = receipt_data(await owner.sell(SWORD, MAREN, 1))
            assert offer["status"] == "offer" and offer["returned"] == came_back
            offer_id = next(option["offer_id"] for option in offer["options"] if option["kind"] == "consignment")
            assert receipt_data(await owner.sell(SWORD, MAREN, 1, offer_id))["status"] == "consigned"

        after_player, after_inventory = await rows(owner.player_id)
        expected_stack = {**before_inventory.get((SWORD, False), {"equipped": False}), "quantity": 2}
        if read == "ledger":
            expected_stack["quantity"] = 3
        assert after_inventory == {**before_inventory, (SWORD, False): expected_stack}
        assert after_player["gold"] == before_player["gold"]
        assert after_player["inventory_revision"] > before_player["inventory_revision"]
        assert await rows(visitor.player_id) == visitor_before
        state, *_ = await merchant_row(MAREN) or ({},)
        assert all(item["consignment_id"] != entry["consignment_id"] for item in state["consigned_items"])
        publications = reader.publications[previous_packets:]
        assert len(publications) == (2 if read == "sale" else 1)
        packet, snapshot = publications[-1]
        assert packet["type"] == E.INVENTORY_UPDATED and packet["player_id"] == owner.player_id
        if read == "ledger":
            assert reader.inventory_destinations[owner.player_id] == [owner.player_id]
        assert packet["inventory_revision"] == str(after_player["inventory_revision"])
        assert {(item["id"], item["tainted"]): item["slot_info"] for item in packet["inventory"]} == after_inventory
        assert snapshot == (after_player, after_inventory)
        assert receipt_data(await visitor.ledger(MAREN)) == {"npc_id": MAREN, "entries": []}
        if offline:
            owner = SaleSession(owner.player_id, owner.primary_id, INN)
            await reconnect.enter_async_context(owner.session)
            await owner.session.start(MerchantAgent())
        if read == "ledger":
            assert receipt_data(await owner.ledger(MAREN)) == {"npc_id": MAREN, "entries": [], "returned": came_back}
        assert "returned" not in receipt_data(await owner.ledger(MAREN))
        assert (await owner.collect(MAREN, entry["consignment_id"])).is_error
        final, *_ = await merchant_row(MAREN) or ({},)
        assert final["current_inventory"] == state["current_inventory"]
        assert await rows(owner.player_id) == (after_player, after_inventory)
        assert reader.publications[previous_packets:] == publications


async def test_collection_reports_other_goods_returned_unsold(
    reset_db_pool: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    day = db_mutations_merchant.aethos_today()
    monkeypatch.setattr(db_mutations_merchant, "aethos_today", lambda: day)
    async with merchant_session(npc=MAREN, location=INN, disposition="friendly", held=2) as sale:
        expired = await consign(sale)
        day = expired["sale_day"]
        ready = await consign(sale)
        day = expired["expiry_day"]
        result = receipt_data(await sale.collect(MAREN, ready["consignment_id"]))
        assert result["status"] == "collected"
        assert result["returned"] == [{"consignment_id": expired["consignment_id"], "item_id": SWORD, "quantity": 1}]
        assert receipt_data(await sale.ledger(MAREN)) == {"npc_id": MAREN, "entries": []}


async def test_pending_ledger_survives_sales_and_only_owner_can_collect(
    reset_db_pool: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    day = db_mutations_merchant.aethos_today()
    monkeypatch.setattr(db_mutations_merchant, "aethos_today", lambda: day)
    monkeypatch.setattr(consignment, "roll", partial(dice.roll, rng=Random(0)))
    async with (
        merchant_session(npc=MAREN, location=INN, disposition="friendly", held=1) as first,
        merchant_session(npc=MAREN, location=INN, disposition="friendly", own_merchant=False, held=1) as second,
    ):
        await fund_merchant(MAREN, 13)
        entry = await consign(first)
        original = (await first.ledger(MAREN)).output
        day += 1
        await stock(second.player_id, "club_wooden", 1)
        assert receipt_data(await second.sell("club_wooden", MAREN, 1))["status"] == "sold"
        assert (await first.ledger(MAREN)).output == original
        assert receipt_data(await second.ledger(MAREN))["entries"] == []
        other = await consign(second)
        day = entry["expiry_day"] - 1
        assert receipt_data(await first.ledger(MAREN))["entries"][0]["status"] == "ready"
        before = await merchant_row(MAREN), await rows(first.player_id), await rows(second.player_id)
        packets = first.packets.copy(), second.packets.copy()
        assert (await second.collect(MAREN, entry["consignment_id"])).is_error
        assert (await merchant_row(MAREN), await rows(first.player_id), await rows(second.player_id)) == before
        assert (first.packets, second.packets) == packets
        assert receipt_data(await first.collect(MAREN, entry["consignment_id"]))["status"] == "collected"
        day += 1
        assert receipt_data(await first.ledger(MAREN))["entries"] == []
        assert (await rows(first.player_id))[1] == {}
        (retained,) = receipt_data(await second.ledger(MAREN))["entries"]
        assert retained["consignment_id"] == other["consignment_id"]


@pytest.mark.parametrize("first_reader", ["ledger", "collection"])
async def test_queued_collection_and_foreign_ledger_share_seventh_dawn(
    reset_db_pool: str, monkeypatch: pytest.MonkeyPatch, first_reader: str
) -> None:
    day = db_mutations_merchant.aethos_today()
    monkeypatch.setattr(db_mutations_merchant, "aethos_today", lambda: day)
    async with (
        merchant_session(npc=MAREN, location=INN, disposition="friendly", held=1) as owner,
        merchant_session(npc=MAREN, location=INN, own_merchant=False, held=0) as visitor,
    ):
        await fund_merchant(MAREN, 13)
        entry = await consign(owner)
        day = entry["expiry_day"] - 1
        async with asyncio.TaskGroup() as tasks:
            async with db.transaction() as blocker:
                await blocker.fetchval("SELECT data FROM merchant_state WHERE npc_id=$1 FOR UPDATE", MAREN)
                commands = {
                    "ledger": partial(visitor.ledger, MAREN),
                    "collection": partial(owner.collect, MAREN, entry["consignment_id"]),
                }
                second_reader = "collection" if first_reader == "ledger" else "ledger"
                first = tasks.create_task(commands[first_reader]())
                await wait_for_merchant_readers(1)
                second = tasks.create_task(commands[second_reader]())
                await wait_for_merchant_readers(2)
                day += 1
        ledger, collection = (first, second) if first_reader == "ledger" else (second, first)
        assert receipt_data(ledger.result())["entries"] == []
        result = collection.result()
        response = receipt_data(result)
        assert response["status"] == "returned"
        assert response["returned"] == [{"consignment_id": entry["consignment_id"], "item_id": SWORD, "quantity": 1}]
        if first_reader == "ledger":
            assert not owner.publications[1:]
        else:
            assert not visitor.publications
        player, inventory = await rows(owner.player_id)
        assert player["gold"] == 7 and inventory[(SWORD, False)]["quantity"] == 1
        state, *_ = await merchant_row(MAREN) or ({},)
        assert state["consigned_items"] == []
        ((packet, snapshot),) = owner.publications[1:] + visitor.publications
        assert packet["type"] == E.INVENTORY_UPDATED and packet["player_id"] == owner.player_id
        assert snapshot == (player, inventory)
