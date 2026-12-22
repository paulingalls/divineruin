from decimal import Decimal

import pytest
from acceptance.merchant_harness import merchant_session, rows
from acceptance.test_buy_from_merchant import result, sink_rows, snapshot
from acceptance.test_traveling_merchant import BROWSE, FIRST_CART, FIRST_DAY, TOWN, TRAVELER, visit_morning
from quest_fixtures import stored_quest_progress

import db
import traveling_merchant
from db_mutations import set_player_quest

BELL = ("fixture_bell", "fixture_clear_bell", 1, "fixture_road_notes")
BEACON = ("fixture_beacon_watch", "fixture_take_watch", 0, "fixture_beacon_sketch")


@pytest.mark.parametrize(("quest", "stage", "index", "item"), [BELL, BEACON])
async def test_stage_rumor_browse_and_repeat_purchase(
    reset_db_pool: str, monkeypatch: pytest.MonkeyPatch, quest: str, stage: str, index: int, item: str
) -> None:
    monkeypatch.setattr(traveling_merchant, "now", lambda: visit_morning(FIRST_DAY))
    async with merchant_session(location=TOWN, npc=TRAVELER, gold=100, held=0) as trade:
        assert result(await trade.browse(TRAVELER))["rumors"] == []
        assert result(await trade.purchase(item, TRAVELER, 1))["status"] == "refused"
        await set_player_quest(trade.player_id, quest, await stored_quest_progress(quest, index, status="active"))
        # Eligibility alone produces a quote, including before an eligible browse.
        quote = result(await trade.purchase(item, TRAVELER, 2))
        assert quote["status"] == "offer"
        (rumor,) = result(await trade.browse(TRAVELER))["rumors"]
        assert (rumor["item_id"], rumor["quest_id"], rumor["stage_id"]) == (item, quest, stage)
        assert rumor["name"] and rumor["hook"].strip() and rumor["hook"].splitlines() == [rumor["hook"]]
        named = result(await trade.browse(TRAVELER, rumor["name"]))
        assert named["item_id"] == item and named["in_stock"] and named["rumors"] == [rumor]

        pool = await db.get_pool()
        quest_sql = "SELECT * FROM player_quests WHERE player_id=$1 ORDER BY quest_id"
        quests = await pool.fetch(quest_sql, trade.player_id)
        merchant_before, _, _, _ = await snapshot(trade, TRAVELER)
        total = 0
        for quantity in (2, 1):
            if quantity == 1:
                quote = result(await trade.purchase(item, TRAVELER, quantity))
                assert quote["status"] == "offer"
            purchased = result(await trade.purchase(item, TRAVELER, quantity, quote["offer_id"]))
            assert purchased["status"] == "purchased"
            total += quote["total_price_sp"]
        merchant, player, sinks, packets = await snapshot(trade, TRAVELER)
        assert merchant[0]["current_inventory"] == FIRST_CART
        assert merchant[0]["current_gold_sp"] == merchant_before[0]["current_gold_sp"] + total
        assert player[1][item, False]["quantity"] == 3
        assert Decimal(str(player[0]["gold"])) == 100 - Decimal(total) / 10
        assert len(sinks) == 2 and sum(sink["amount_sp"] for sink in sinks) == total
        assert {sink["sink_category"] for sink in sinks} == {"lifestyle"}
        assert await pool.fetch(quest_sql, trade.player_id) == quests
        assert {packet["type"] for packet in packets} >= {"currency_spent", "inventory_updated"}
        assert all("quest" not in packet["type"] for packet in packets)


async def test_party_rumors_scope_and_confirm_against_current_stage(
    reset_db_pool: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(traveling_merchant, "now", lambda: visit_morning(FIRST_DAY))
    async with merchant_session(location=TOWN, npc=TRAVELER, gold=100, held=0, guest=True) as trade:
        guest, primary = trade.player_id, trade.primary_id
        bell, _, index, item = BELL
        watch, _, beacon_index, beacon_item = BEACON
        await set_player_quest(primary, bell, await stored_quest_progress(bell, index))
        await set_player_quest(guest, watch, await stored_quest_progress(watch, beacon_index))
        guest_receipt = result(await trade.browse(TRAVELER))
        primary_receipt = result(await trade.command(BROWSE, actor=primary, npc_id=TRAVELER))
        assert [entry["item_id"] for entry in guest_receipt["rumors"]] == [beacon_item]
        (rumor,) = primary_receipt["rumors"]
        assert rumor["item_id"] == item
        assert primary_receipt["feature_item"] == guest_receipt["feature_item"]
        assert result(await trade.browse(TRAVELER)) == guest_receipt
        inquiry = await trade.browse(TRAVELER, rumor["name"])
        assert inquiry.is_error and rumor["hook"] not in inquiry.output

        await set_player_quest(guest, bell, await stored_quest_progress(bell, index))
        args = {"npc_id": TRAVELER, "item_id": item, "quantity": 1}
        primary_quote = result(await trade.command("purchase_item", actor=primary, **args))
        guest_quote = result(await trade.purchase(item, TRAVELER, 1))
        before = await snapshot(trade, TRAVELER), await rows(primary), await sink_rows(primary)
        other = result(await trade.purchase(item, TRAVELER, 1, primary_quote["offer_id"]))
        assert other["status"] == "offer" and other["offer_id"] == guest_quote["offer_id"]

        await set_player_quest(guest, bell, await stored_quest_progress(bell, index - 1))
        stale = result(await trade.purchase(item, TRAVELER, 1, guest_quote["offer_id"]))
        assert stale["status"] == "refused" and rumor["hook"] not in str(stale)
        assert result(await trade.browse(TRAVELER)) == guest_receipt
        await set_player_quest(guest, bell, await stored_quest_progress(bell, index, status="completed"))
        assert result(await trade.purchase(item, TRAVELER, 1, guest_quote["offer_id"]))["status"] == "refused"
        assert result(await trade.browse(TRAVELER)) == guest_receipt
        assert (await snapshot(trade, TRAVELER), await rows(primary), await sink_rows(primary)) == before

        await set_player_quest(guest, bell, await stored_quest_progress(bell, index))
        assert result(await trade.purchase(item, TRAVELER, 1, guest_quote["offer_id"]))["status"] == "purchased"
        assert (await rows(primary), await sink_rows(primary)) == before[1:]
        assert (
            result(await trade.command("purchase_item", actor=primary, **args, offer_id=primary_quote["offer_id"]))[
                "status"
            ]
            == "purchased"
        )
