import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from itertools import combinations, pairwise
from pathlib import Path

import asyncpg
import pytest
from acceptance.first_episode_harness import episode
from acceptance.merchant_harness import (
    PIP,
    SUPPLY_HOUSE,
    audit_merchant_updates,
    merchant_player_gold,
    merchant_scope,
    merchant_session,
    merchant_updates,
    rows,
    stock,
    wait_for_merchant_readers,
)
from acceptance.test_buy_from_merchant import result, sink_rows, snapshot
from acceptance.test_merchant_restock import merchant_state
from livekit.agents.llm import FunctionCallOutput

import db
import db_mutations
import db_mutations_sink
import traveling_merchant as traveler
from aethos_clock import aethos_dawn
from creation_rules import build_character_data
from db_content_queries import get_item, get_npc
from voices import VOICES

TRAVELER = "fixture_umi"
TOWN = SUPPLY_HOUSE
BROWSE = "query_merchant_inventory"
FIRST_DAY = 7
NEXT_DAY = 10
LEAVES = "tomorrow at 20:00"
ROPE = "rope_hemp"
OIL = "oil_flask"
EXOTIC = "rare_crafting_reagents"
STAR_CHART = "aelindran_star_chart"
RELIQUARY = "sealed_temple_reliquary"
BLADE = "drathian_ceremonial_blade"
MINING_TOOL = "keldaran_mining_tool"
BASICS = dict.fromkeys(("healers_kit", "lantern_hooded", "tent_two", "grappling_hook", "holy_symbol"), 1)
FIRST_CART = {**BASICS, "ink_quill": 1, "crystal_flask": 1, "imported_spices": 1, EXOTIC: 1, STAR_CHART: 1}
NEXT_CART = {**BASICS, "climbing_kit": 1, "foreign_cultural_goods": 1, EXOTIC: 1, RELIQUARY: 1}


def visit_morning(day: int) -> datetime:
    return aethos_dawn(day) + timedelta(hours=2)


def refusal(reply: FunctionCallOutput, reason: str, leaves: str) -> None:
    assert reply.is_error and reason in reply.output and f"leaves_at: {leaves}" in reply.output, reply.output


async def test_aethos_schedule_is_repeatable_across_weeks(reset_db_pool: str) -> None:
    npc = await get_npc(TRAVELER)
    assert npc is not None
    itinerary = traveler.parse_itinerary(TRAVELER, npc)
    assert itinerary is not None
    weeks = range(2000)
    calendar = [traveler.visits_for_week(TRAVELER, itinerary, week) for week in weeks]
    assert calendar == [traveler.visits_for_week(TRAVELER, itinerary, week) for week in reversed(weeks)][::-1]
    assert [(v.arrival_day, v.last_day) for v in calendar[0]] == [(0, 0), (3, 4)]
    assert [(v.arrival_day, v.last_day) for v in calendar[1]] == [(7, 8), (10, 11)]
    for first, second in combinations(range(6), 2):
        if not 3 <= second - first <= 4:
            continue
        route = traveler.Itinerary(TOWN, (first, second), 360, 1200, itinerary.feature_rotation)
        intervals = []
        for week in weeks:
            a, b = traveler.visits_for_week(TRAVELER, route, week)
            assert (a.arrival_day, b.arrival_day) == (week * 7 + first, week * 7 + second)
            intervals.extend((a, b))
        assert len({visit.id for visit in intervals}) == 2 * len(weeks)
        assert all(visit.last_day - visit.arrival_day in (0, 1) for visit in intervals)
        assert all(b.arrival_day - a.last_day >= 2 for a, b in pairwise(intervals))


async def test_feature_rotation_follows_scheduled_visits(
    reset_db_pool: str, set_aethos_clock: Callable[[int | datetime], None]
) -> None:
    expected = ((FIRST_DAY, STAR_CHART), (NEXT_DAY, RELIQUARY), (14, BLADE), (17, MINING_TOOL), (21, STAR_CHART))
    set_aethos_clock(visit_morning(FIRST_DAY))
    npc = await get_npc(TRAVELER)
    assert npc is not None
    rotation = {entry["item_id"]: entry["road_story"] for entry in npc["itinerary"]["feature_rotation"]}
    async with merchant_session(location=TOWN, npc=TRAVELER, held=0) as trade:
        for day, item_id in expected:
            set_aethos_clock(visit_morning(day))
            feature = result(await trade.browse(TRAVELER))["feature_item"]
            item = await get_item(item_id)
            assert item is not None
            story = rotation[item_id]
            assert story.strip() and story.splitlines() == [story]
            assert feature == dict(item_id=item_id, name=item["name"], road_story=story, quantity=1, in_stock=True)
            state = await merchant_state(TRAVELER)
            assert state["visit_id"] == f"{TRAVELER}:visit:{day}"
            assert {key: count for key, count in state["current_inventory"].items() if key in rotation} == {item_id: 1}

    async with merchant_session(location=TOWN, npc=TRAVELER, held=0) as trade:
        assert result(await trade.browse(TRAVELER))["feature_item"] == feature


async def test_registered_visit_lifecycle(
    livekit_server: dict[str, str],
    reset_db_pool: str,
    tmp_path: Path,
    set_aethos_clock: Callable[[int | datetime], None],
) -> None:
    set_aethos_clock(visit_morning(FIRST_DAY))

    async def prepare(pid: str) -> None:
        data = build_character_data("Vale", "human", "warrior", "kaelen", "", created_at=datetime.now(UTC))
        data.update(session_count=7, location_id="fixture_supply_lane", gold=100)
        await db_mutations.create_player(pid, None, data)
        await db_mutations.set_player_flag(pid, "onboarding_beat", 5)
        for npc in (TRAVELER, PIP):
            await db_mutations.set_npc_disposition(npc, pid, "friendly", "fixture")
        await stock(pid, ROPE, 5)

    async with (
        merchant_scope(PIP),
        merchant_scope(TRAVELER),
        episode(livekit_server, tmp_path, prepare=prepare, initial_agent="ExplorationAgent") as run,
    ):
        result(await run.turn("enter_mode", mode="trade", encounter_id=""))
        pip = result(await run.turn("sell_item", npc_id=PIP, item_id=ROPE, quantity=3, offer_id=""))
        consignment = next(option["offer_id"] for option in pip["options"] if option["kind"] == "consignment")
        refusal(await run.turn(BROWSE, npc_id=TRAVELER, item_name=""), "isn't here", LEAVES)
        result(await run.turn("conclude_trade"))
        result(await run.turn("move_player", destination_id=TOWN))
        scene = result(await run.turn("enter_location", location_id=TOWN))
        npc_id = next(npc["id"] for npc in scene["npcs"] if npc["id"] == TRAVELER)
        entry = result(await run.turn("enter_mode", mode="trade", encounter_id=""))
        voice = next(npc["voice_id"] for npc in entry["present_npcs"] if npc["id"] == npc_id)
        assert voice == "ROLE_FIXTURE_UMI" and voice in VOICES

        first = result(await run.turn(BROWSE, npc_id=npc_id, item_name=""))
        initial = await merchant_state(npc_id)
        feature = first["feature_item"]
        assert (feature["item_id"], feature["name"], feature["quantity"], feature["in_stock"]) == (
            STAR_CHART,
            "Aelindran Star Chart",
            1,
            True,
        )
        feature_inquiry = result(await run.turn(BROWSE, npc_id=npc_id, item_name=feature["name"]))
        assert feature_inquiry["tier"] == 3 and feature_inquiry["feature_item"] == feature
        refusal(await run.turn(BROWSE, npc_id=npc_id, item_name="Sealed Temple Reliquary"), "doesn't carry", LEAVES)
        assert first["leaves_at"] == LEAVES
        assert initial["visit_id"] == f"{TRAVELER}:visit:{FIRST_DAY}"
        assert initial["current_inventory"] == FIRST_CART and initial["current_gold_sp"] == 13
        inquiry = result(await run.turn(BROWSE, npc_id=npc_id, item_name="Rare Crafting Reagents"))
        assert (inquiry["item_id"], inquiry["tier"], inquiry["in_stock"], inquiry["leaves_at"]) == (
            EXOTIC,
            2,
            True,
            LEAVES,
        )

        before = await rows(run.player_id)
        refusal(
            await run.turn("sell_item", npc_id=npc_id, item_id=ROPE, quantity=3, offer_id=consignment),
            "do not take consignments",
            LEAVES,
        )
        assert await rows(run.player_id) == before and await merchant_state(npc_id) == initial
        sale = result(await run.turn("sell_item", npc_id=npc_id, item_id=ROPE, quantity=2, offer_id=""))
        assert (sale["status"], sale["unit_price_sp"], sale["total_price_sp"], sale["leaves_at"]) == (
            "sold",
            5,
            10,
            LEAVES,
        )
        assert await merchant_player_gold(run.player_id) == 101
        assert (await rows(run.player_id))[1][ROPE, False]["quantity"] == 3
        assert (await merchant_state(npc_id))["current_gold_sp"] == 3

        trade = {"npc_id": npc_id, "item_id": EXOTIC, "quantity": 1}
        quoted = result(await run.turn("purchase_item", **trade, offer_id=""))
        bought = result(await run.turn("purchase_item", **trade, offer_id=quoted["offer_id"]))
        assert bought["status"] == "purchased" and bought["leaves_at"] == LEAVES
        assert (await rows(run.player_id))[1][EXOTIC, False]["quantity"] == 1
        event_types = ("currency_spent", "inventory_updated")
        packet_counts = [len(run.packets(event)) for event in event_types]
        trade["item_id"] = STAR_CHART
        feature_quote = result(await run.turn("purchase_item", **trade, offer_id=""))
        feature_bought = result(await run.turn("purchase_item", **trade, offer_id=feature_quote["offer_id"]))
        spent_feature = {**feature, "quantity": 0, "in_stock": False}
        assert feature_bought["status"] == "purchased" and feature_bought["feature_item"] == spent_feature
        assert (await rows(run.player_id))[1][STAR_CHART, False]["quantity"] == 1
        assert [(sink["item_id"], sink["sink_category"]) for sink in await sink_rows(run.player_id)] == [
            (EXOTIC, "lifestyle"),
            (STAR_CHART, "lifestyle"),
        ]
        again = result(await run.turn("purchase_item", **trade, offer_id=""))
        assert again["status"] == "refused" and again["feature_item"] == spent_feature
        depleted = {**FIRST_CART, EXOTIC: 0, STAR_CHART: 0}
        today = await merchant_state(npc_id)
        assert today["current_inventory"] == depleted
        assert today["current_gold_sp"] == 3 + bought["total_price_sp"] + feature_bought["total_price_sp"]
        assert today["buyback_history"] == {ROPE: 2}
        assert [len(run.packets(event)) for event in event_types] == [count + 1 for count in packet_counts]

        set_aethos_clock(visit_morning(FIRST_DAY + 1))
        assert result(await run.turn(BROWSE, npc_id=npc_id, item_name="Rare Crafting Reagents"))["in_stock"] is False
        assert result(await run.turn(BROWSE, npc_id=npc_id, item_name=feature["name"]))["feature_item"] == spent_feature
        dawn = await merchant_state(npc_id)
        assert dawn["visit_id"] == initial["visit_id"] and dawn["current_inventory"] == depleted
        assert dawn["current_gold_sp"] == 13 and dawn["buyback_history"] == {}
        set_aethos_clock(aethos_dawn(FIRST_DAY + 2))
        refusal(await run.turn(BROWSE, npc_id=npc_id, item_name=""), "isn't here", "in 2 days at 20:00")
        result(await run.turn("conclude_trade"))
        scene = result(await run.turn("enter_location", location_id=TOWN))
        assert all(npc["id"] != npc_id for npc in scene["npcs"])
        set_aethos_clock(visit_morning(NEXT_DAY + 1))
        scene = result(await run.turn("enter_location", location_id=TOWN))
        assert any(npc["id"] == npc_id for npc in scene["npcs"])
        result(await run.turn("enter_mode", mode="trade", encounter_id=""))
        assert result(await run.turn(BROWSE, npc_id=npc_id, item_name=""))["leaves_at"] == "today at 20:00"
        next_cart = await merchant_state(npc_id)
        assert (next_cart["visit_id"], next_cart["current_inventory"]) == (f"{TRAVELER}:visit:{NEXT_DAY}", NEXT_CART)
        for name, item_id in (
            ("Foreign Cultural Goods", "foreign_cultural_goods"),
            ("Rare Crafting Reagents", EXOTIC),
        ):
            item = result(await run.turn(BROWSE, npc_id=npc_id, item_name=name))
            assert (item["item_id"], item["in_stock"], item["tier"]) == (item_id, True, 2)


async def test_departure_refuses_trade_and_old_quote(
    reset_db_pool: str, set_aethos_clock: Callable[[int | datetime], None]
) -> None:
    dusk = aethos_dawn(FIRST_DAY) + timedelta(hours=30)
    set_aethos_clock(dusk - timedelta(microseconds=1))
    async with merchant_session(location=TOWN, npc=TRAVELER, item=ROPE) as trade:
        quote = result(await trade.purchase(OIL, TRAVELER, 1))
        assert quote["status"] == "offer" and quote["leaves_at"] == LEAVES
        before = await snapshot(trade, TRAVELER)
        set_aethos_clock(dusk)
        refusal(await trade.purchase(OIL, TRAVELER, 1, quote["offer_id"]), "isn't here", LEAVES)
        set_aethos_clock(visit_morning(FIRST_DAY + 1) - timedelta(microseconds=1))
        refusal(await trade.browse(TRAVELER), "isn't here", "today at 20:00")
        for time, leaves, returns in (
            (dusk, LEAVES, "tomorrow at 06:00"),
            (aethos_dawn(FIRST_DAY + 2), "in 2 days at 20:00", "tomorrow at 06:00"),
        ):
            set_aethos_clock(time)
            for tool, args in (
                ("purchase_item", {"item_id": OIL, "quantity": 1}),
                ("sell_item", {"item_id": ROPE, "quantity": 1}),
                ("query_merchant_ledger", {}),
                ("collect_consignment", {"consignment_id": "unknown"}),
            ):
                reply = await trade.command(tool, npc_id=TRAVELER, **args)
                refusal(reply, "isn't here", leaves)
                assert f"returns_at: {returns}" in reply.output
        assert await snapshot(trade, TRAVELER) == before


async def test_contending_first_reads_write_one_cart(
    reset_db_pool: str, set_aethos_clock: Callable[[int | datetime], None]
) -> None:
    set_aethos_clock(visit_morning(FIRST_DAY))
    async with (
        merchant_session(location=TOWN, npc=TRAVELER, held=0) as first,
        merchant_session(location=TOWN, npc=TRAVELER, held=0, own_merchant=False) as second,
        audit_merchant_updates(),
    ):
        assert (await snapshot(first, TRAVELER))[0] is None
        async with asyncio.TaskGroup() as group:
            async with db.transaction() as blocker:
                await blocker.execute("LOCK TABLE merchant_state IN SHARE MODE")
                reads = [group.create_task(trade.browse(TRAVELER)) for trade in (first, second)]
                await wait_for_merchant_readers(2)
        first_cart = result(reads[0].result())
        assert first_cart == result(reads[1].result())
        assert EXOTIC in {item["item_id"] for item in first_cart["highlights"]}
        assert (first_cart["feature_item"]["item_id"], first_cart["feature_item"]["quantity"]) == (STAR_CHART, 1)
        assert await merchant_updates(TRAVELER) == 1
        assert (await merchant_state(TRAVELER))["current_inventory"] == FIRST_CART
        await second.browse(TRAVELER)
        assert await merchant_updates(TRAVELER) == 1


@pytest.mark.parametrize("gold", ["0.5", "0.6"])
async def test_purchase_premium_funds_and_replay(
    reset_db_pool: str, monkeypatch: pytest.MonkeyPatch, set_aethos_clock: Callable[[int | datetime], None], gold: str
) -> None:
    set_aethos_clock(visit_morning(FIRST_DAY))
    async with merchant_session(
        location=TOWN, npc=TRAVELER, held=0, gold=Decimal(gold), disposition="friendly"
    ) as trade:
        shelf = result(await trade.browse(TRAVELER, "Oil Flask"))
        assert (shelf["tier"], shelf["in_stock"], shelf["leaves_at"]) == (1, True, LEAVES)
        before = await snapshot(trade, TRAVELER)
        quote = result(await trade.purchase(OIL, TRAVELER, 5))
        assert quote["leaves_at"] == LEAVES
        assert await snapshot(trade, TRAVELER) == before
        if gold == "0.5":
            assert (quote["status"], quote.get("reason")) == ("refused", "insufficient_funds")
            return
        assert quote["total_price_sp"] == 6

        async def reject_sink(*_args: object, **_kwargs: object) -> None:
            raise asyncpg.CheckViolationError("injected traveling purchase sink failure")

        with monkeypatch.context() as fault:
            fault.setattr(db_mutations_sink, "record_merchant_purchase", reject_sink)
            assert (await trade.purchase(OIL, TRAVELER, 5, quote["offer_id"])).is_error
        assert await snapshot(trade, TRAVELER) == before

        bought = result(await trade.purchase(OIL, TRAVELER, 5, quote["offer_id"]))
        assert (bought["status"], bought["total_price_sp"], bought["new_item_count"]) == ("purchased", 6, 5)
        state, player, sinks, packets = await snapshot(trade, TRAVELER)
        assert state[0]["current_gold_sp"] == 19 and state[0]["current_inventory"] == FIRST_CART
        assert player[0]["gold"] == 0 and player[1][OIL, False]["quantity"] == 5
        (sink,) = sinks
        assert sink["sink_category"] == "subsistence"
        assert sink["amount_sp"] == 6 and json.loads(sink["context"]).get("premium_sp") == 1
        assert {packet["type"] for packet in packets} >= {"currency_spent", "inventory_updated"}
        assert result(await trade.purchase(OIL, TRAVELER, 5, quote["offer_id"]))["status"] == "refused"
        assert await snapshot(trade, TRAVELER) == (state, player, sinks, packets)


async def test_checkout_closes_before_commit(
    reset_db_pool: str, monkeypatch: pytest.MonkeyPatch, set_aethos_clock: Callable[[int | datetime], None]
) -> None:
    opening = visit_morning(FIRST_DAY)
    set_aethos_clock(opening)
    async with merchant_session(location=TOWN, npc=TRAVELER, held=0) as trade:
        quote = result(await trade.purchase(OIL, TRAVELER, 5))
        before = await snapshot(trade, TRAVELER)
        record_purchase = db_mutations_sink.record_merchant_purchase

        async def close_during_purchase(*args, **kwargs) -> None:
            await record_purchase(*args, **kwargs)
            set_aethos_clock(opening + timedelta(hours=28))

        monkeypatch.setattr(db_mutations_sink, "record_merchant_purchase", close_during_purchase)
        reply = await trade.purchase(OIL, TRAVELER, 5, quote["offer_id"])
        assert await snapshot(trade, TRAVELER) == before
        refusal(reply, "isn't here", LEAVES)


@pytest.mark.parametrize("disposition", ["neutral", "friendly"])
async def test_sale_rounds_per_unit_and_cash_only(
    reset_db_pool: str, set_aethos_clock: Callable[[int | datetime], None], disposition: str
) -> None:
    set_aethos_clock(visit_morning(FIRST_DAY))
    async with merchant_session(location=TOWN, npc=TRAVELER, item=ROPE, held=5, disposition=disposition) as trade:
        sold = result(await trade.sell(ROPE, TRAVELER, 1))
        assert (sold["total_price_sp"], sold["leaves_at"]) == (5, LEAVES)
        if disposition == "neutral":
            return
        partial = result(await trade.sell(ROPE, TRAVELER, 3))
        assert partial["leaves_at"] == LEAVES
        assert [(option["kind"], option["total_price_sp"]) for option in partial["options"]] == [("partial", 8)]
        (cash,) = partial["options"]
        paid = result(await trade.sell(ROPE, TRAVELER, 3, cash["offer_id"]))
        assert paid["status"] == "sold" and paid["total_price_sp"] == 8
        assert (await merchant_state(TRAVELER))["current_gold_sp"] == 0
        empty = result(await trade.sell(ROPE, TRAVELER, 1))
        assert (empty["status"], empty["leaves_at"]) == ("refused", LEAVES)
        refusal(await trade.sell(ROPE, TRAVELER, 0), "Sell at least one item", LEAVES)
        refusal(await trade.collect(TRAVELER, "unknown"), "no consignment", LEAVES)
