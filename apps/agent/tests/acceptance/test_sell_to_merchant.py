# proof-family: merchant-sales
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from acceptance.first_episode_harness import episode, until
from acceptance.merchant_harness import (
    EBB,
    EXCHANGE,
    SWORD,
    fund_merchant,
    merchant_player_gold,
    merchant_row,
    merchant_scope,
    merchant_session,
    rows,
    stock,
)
from acceptance.play_event_rows import ledger_rows
from acceptance.seeds import seed_gold
from livekit.agents import llm
from livekit.agents.llm.utils import prepare_function_arguments
from livekit.agents.voice import RunContext
from pack_files import pack_file

import db
import db_content_queries
import db_mutations
import db_queries
import event_types as E
import inventory_pools
import pricing_queries
from creation_rules import build_character_data
from exploration_agent import ExplorationAgent
from inventory_selection import stack_selector
from session_data import SessionData


@pytest.mark.parametrize(
    "setup,unit,total",
    [
        pytest.param({}, 50, 100, id="neutral"),
        pytest.param({"disposition": "friendly", "held": 3, "tainted": 1}, 55, 110, id="friendly"),
        pytest.param({"disposition": "unfriendly", "guest": True}, 45, 90, id="unfriendly-guest"),
    ],
)
async def test_sale_commits_receipt_and_snapshots(
    reset_db_pool: str, setup: dict[str, Any], unit: int, total: int
) -> None:
    npc = setup.get("npc", EBB)
    guest = setup.get("guest", False)
    async with merchant_session(**{"location": EXCHANGE, "npc": EBB, **setup, "register_session": True}) as sale:
        await stock(sale.player_id, "healing_potion", 1)
        if guest:
            await stock(sale.primary_id, SWORD, 2)
            primary_before = await rows(sale.primary_id)
        before_player, before_inventory = await rows(sale.player_id)

        marks = (
            ("", "fixture_tidemenders_circle")
            if setup.get("held")
            else ("fixture_tidemenders_circle" if guest else "",)
        )
        for mark in marks:
            await db_mutations.add_inventory_item(sale.player_id, SWORD, 7, tainted=False, stolen_from=mark)
        before = await db_queries.get_inventory_snapshot(sale.player_id)
        marked = [item for item in before["inventory"] if item["stolen_from"] is not None]
        before_gold = await merchant_player_gold(sale.player_id)
        receipt = await sale.sell(SWORD, npc, 2)
        after_gold = await merchant_player_gold(sale.player_id)
        assert await ledger_rows(await db.get_pool(), sale.player_id, "gold") == [
            (sale.data.session_id, {"source": "sale", "amount": after_gold - before_gold, "balance": after_gold})
        ]

        after_player, after_inventory = await rows(sale.player_id)
        assert after_player["gold"] == before_player["gold"] + total / 10
        if before_inventory[(SWORD, False)]["quantity"] == 2:
            del before_inventory[(SWORD, False)]
        else:
            before_inventory[(SWORD, False)]["quantity"] -= 2
        assert after_inventory == before_inventory
        if guest:
            assert await rows(sale.primary_id) == primary_before
        assert not receipt.is_error, receipt.output
        assert json.loads(receipt.output) == {
            "status": "sold",
            "item_id": SWORD,
            "npc_id": npc,
            "quantity": 2,
            "unit_price_sp": unit,
            "total_price_sp": total,
        }
        snapshot = await db_queries.get_inventory_snapshot(sale.player_id)
        assert [item for item in snapshot["inventory"] if item["stolen_from"] is not None] == marked
        assert snapshot["player_id"] == sale.player_id
        assert isinstance(snapshot["inventory_revision"], str)
        assert int(snapshot["inventory_revision"]) > int(before_player["inventory_revision"])
        assert sale.publications == [
            (
                {
                    "type": E.CURRENCY_GAINED,
                    "player_id": sale.player_id,
                    "amount": float(after_gold - before_gold),
                    "currency": "gold",
                    "source": "sale",
                    "new_balance": float(after_gold),
                },
                (after_player, after_inventory),
            ),
            ({"type": E.INVENTORY_UPDATED, **snapshot}, (after_player, after_inventory)),
        ]

        if not before_inventory.get((SWORD, False)):
            merchant, publications = await merchant_row(npc), sale.publications.copy()
            for selector in (SWORD, stack_selector(SWORD, False, "fixture_tidemenders_circle")):
                refused = await sale.sell(selector, npc, 1)
                assert refused.is_error and "fence" in refused.output, refused.output
            assert await rows(sale.player_id) == (after_player, after_inventory)
            assert await merchant_row(npc) == merchant and sale.publications == publications
            assert await db_queries.get_inventory_snapshot(sale.player_id) == snapshot


async def test_masterwork_sales_pay_each_variant_value(reset_db_pool: str) -> None:
    pricing = json.loads((pack_file("pricing.json")).read_text())[0]
    sale_rate = pricing["sale_rate"] * pricing["sale_disposition_multipliers"]["neutral"]
    pools = json.loads(pack_file("inventory_pools.json").read_text())
    variants = {
        row["item_id"]
        for pool in pools
        for row in pool["tier_3_items"]
        if row.get("rotation_group") == "masterwork_weapons"
    }
    items = {row["id"]: row for row in json.loads(pack_file("items.json").read_text())}
    assert variants
    for item_id in sorted(variants):
        async with merchant_session(npc=EBB, location=EXCHANGE, item=item_id, held=1) as sale:
            before, inventory = await rows(sale.player_id)
            assert inventory[(item_id, False)]["quantity"] == 1
            receipt = await sale.sell(item_id, EBB, 1)
            assert not receipt.is_error, (item_id, receipt.output)
            result = json.loads(receipt.output)
            expected_sp = int(items[item_id]["value_base"] * sale_rate)
            assert (result["status"], result["item_id"], result["unit_price_sp"], result["total_price_sp"]) == (
                "sold",
                item_id,
                expected_sp,
                expected_sp,
            )
            after, inventory = await rows(sale.player_id)
            assert after["gold"] == before["gold"] + expected_sp / 10
            assert (item_id, False) not in inventory


async def test_sale_allocates_at_actual_trade_location(reset_db_pool: str, set_aethos_clock) -> None:
    set_aethos_clock(23)
    location = "fixture_ebb_room"
    async with merchant_session(npc=EBB, location=location, held=1) as sale:
        receipt = await sale.sell(SWORD, EBB, 1)
        assert not receipt.is_error, receipt.output
        assert json.loads(receipt.output)["total_price_sp"] == 50
        state = await merchant_row(EBB)
        assert state is not None and state[0]["max_gold_sp"] == 150
        assert (SWORD, False) not in (await rows(sale.player_id))[1]
        assert sale.publications[0][0]["type"] == E.CURRENCY_GAINED
        assert sale.publications[0][0]["new_balance"] == 12


async def test_fractional_sale_preserves_exact_gold(reset_db_pool: str) -> None:
    async with merchant_session(npc=EBB, location=EXCHANGE, item="club_wooden", held=1) as sale:
        pool = await db.get_pool()
        await seed_gold(pool, sale.player_id, 7.6)

        receipt = await sale.sell("club_wooden", EBB, 1)

        assert not receipt.is_error, receipt.output
        player, _ = await rows(sale.player_id)
        assert player["gold"] == 7.9
        assert sale.publications[0][0]["new_balance"] == 7.9


@pytest.mark.parametrize(
    "overrides,reason,quantity",
    [
        pytest.param({"disposition": "hostile"}, "hostile", 1, id="hostile"),
        pytest.param({"item": "healing_potion"}, "temple", 1, id="wrong_type"),
        pytest.param(
            {"npc": "fixture_pip", "location": "fixture_supply_lane", "item": "quality_longsword"},
            "blacksmith",
            1,
            id="wrong_rarity",
        ),
        pytest.param({"location": "fixture_supply_house"}, "isn't here", 1, id="absent"),
        pytest.param({"npc": "fixture_guide", "location": "fixture_quay"}, "doesn't buy", 1, id="no_pool"),
        pytest.param({}, "at least one", -1, id="negative_quantity"),
        pytest.param({"held": 1}, "only carry 1", 2, id="insufficient"),
        pytest.param({"held": 0}, "aren't carrying", 1, id="missing"),
        pytest.param({"equipped": True}, "equipped", 1, id="equipped"),
        pytest.param({"held": 0, "tainted": 2}, "tainted", 1, id="tainted"),
        pytest.param(
            {"npc": "fixture_pip", "location": "fixture_supply_lane", "item": "fixture_tide_letter"},
            "quest item",
            1,
            id="quest_type",
        ),
        pytest.param({"item": "fixture_watch_token"}, "quest item", 1, id="quest_flag"),
    ],
)
async def test_refusal_preserves_rows(
    reset_db_pool: str, overrides: dict[str, Any], reason: str, quantity: int
) -> None:
    async with merchant_session(**{"location": EXCHANGE, "npc": EBB, **overrides}) as sale:
        npc = overrides.get("npc", EBB)
        before = await rows(sale.player_id)
        assert await merchant_row(npc) is None
        receipt = await sale.sell(overrides.get("item", SWORD), npc, quantity)
        assert await rows(sale.player_id) == before
        assert not sale.publications
        assert receipt.is_error and reason in receipt.output, receipt.output
        assert await merchant_row(npc) is None


def registered_sale() -> llm.FunctionTool:
    from merchant_agent import MerchantAgent

    tool = next(t for t in MerchantAgent().tools if isinstance(t, llm.FunctionTool) and t.info.name == "sell_item")
    return tool


def test_sale_schema_has_only_ids_and_quantity() -> None:
    (schema,) = llm.ToolContext([registered_sale()]).parse_function_tools("openai", strict=True)
    params = schema["function"]["parameters"]
    assert set(params["properties"]) == set(params["required"]) == {"item_id", "npc_id", "quantity", "offer_id"}
    assert params["properties"]["offer_id"]["type"] == ["string", "null"]
    assert params["properties"]["quantity"]["type"] == "integer"
    assert params["additionalProperties"] is False


@pytest.mark.parametrize("quantity", [True, 1.0, 1.5, "2", None])
async def test_quantity_schema_rejections_read_nothing(monkeypatch: pytest.MonkeyPatch, quantity: object) -> None:
    def unexpected_io(*_args: object, **_kwargs: object) -> None:
        pytest.fail("invalid quantity reached a sale read or transaction")

    for mod, name in (
        (db, "transaction"),
        (db, "get_pool"),
        (db_queries, "get_npcs_at_location"),
        (db_queries, "get_player"),
        (db_queries, "get_inventory_item"),
        (db_content_queries, "get_npc"),
        (db_content_queries, "get_item"),
        (inventory_pools, "get_inventory_pools"),
        (pricing_queries, "get_economy_pricing"),
    ):
        monkeypatch.setattr(mod, name, unexpected_io)
    tool = registered_sale()
    context = MagicMock(spec=RunContext)
    context.userdata = SessionData(player_id="seller", location_id=EXCHANGE)
    with pytest.raises(llm.ToolError):
        args, kwargs = prepare_function_arguments(
            fnc=tool,
            json_arguments=json.dumps({"item_id": SWORD, "npc_id": EBB, "quantity": quantity}),
            call_ctx=context,
        )
        await tool(*args, **kwargs)


async def test_spoken_sell_handoff_and_return(
    livekit_server: dict[str, str], reset_db_pool: str, tmp_path: Path
) -> None:
    from merchant_agent import MerchantAgent

    async def prepare(pid: str) -> None:
        data = build_character_data("Vale", "human", "warrior", "kaelen", "", created_at=datetime.now(UTC))
        data.update(session_count=7, location_id=EXCHANGE, gold=7)
        await db_mutations.create_player(pid, None, data)
        await db_mutations.set_npc_disposition(EBB, pid, "neutral", "fixture")
        await stock(pid, SWORD, 2)

    async with (
        merchant_scope(EBB),
        episode(livekit_server, tmp_path, prepare=prepare, initial_agent="ExplorationAgent") as run,
    ):
        await fund_merchant(EBB, 600, current_gold_sp=13)
        utterance = "I want to sell my two shortswords to Ebb."
        run.stt.transcript = utterance
        caller = run.session.current_agent
        assert isinstance(caller, ExplorationAgent)
        region = caller._agent_type
        start = len(run.requests)
        entry = await run.turn("enter_mode", mode="trade", encounter_id="")
        assert not entry.is_error, entry.output
        assert json.loads(entry.output)["status"] == "entered_trade"
        assert isinstance(run.session.current_agent, MerchantAgent)
        assert run.session.userdata.pre_trade_agent_type == region
        run.stt.transcript = "What am I carrying?"
        inventory = await run.turn("query_info", kind="inventory")
        exploration, merchant = [
            next(req for req in run.requests[start:] if verb in {tool.info.name for tool in req["tools"]})
            for verb in ("enter_mode", "sell_item")
        ]
        for request in (exploration, merchant):
            assert any(
                message.text_content == utterance
                for message in request["chat_ctx"].messages()
                if message.role == "user"
            )
        present = next(
            message.text_content
            for message in merchant["chat_ctx"].messages()
            if (message.text_content or "").startswith("Present NPCs at ")
        )
        npc_id = next(npc["id"] for npc in json.loads(present.split("\n", 1)[1]) if npc["name"] == "Ebb")
        assert npc_id == EBB

        item_id = next(item["id"] for item in json.loads(inventory.output)["items"] if item["id"] == SWORD)
        offered = await run.turn("sell_item", item_id=item_id, npc_id=npc_id, quantity=2, offer_id="")
        offer = json.loads(offered.output)
        assert offer["status"] == "offer"
        (partial,) = offer["options"]
        assert (partial["kind"], partial["total_price_sp"]) == ("partial", 13)
        start = len(run.requests)
        run.stt.transcript = "Yes, I'll take the thirteen silver."
        sold = await run.turn("sell_item", item_id=item_id, npc_id=npc_id, quantity=2, offer_id=partial["offer_id"])
        assert any(
            any(
                "If the receipt says offer" in (message.text_content or "")
                for message in request["chat_ctx"].messages()
            )
            and any(getattr(item, "output", None) == offered.output for item in request["chat_ctx"].items)
            for request in run.requests[start:]
        )
        assert not sold.is_error and json.loads(sold.output)["total_price_sp"] == 13, sold.output
        player, inventory = await rows(run.player_id)
        assert (SWORD, False) not in inventory and player["gold"] == 8.3
        await until(lambda: run.packets(E.CURRENCY_GAINED) and run.packets(E.INVENTORY_UPDATED))
        assert run.packets(E.CURRENCY_GAINED)[-1]["new_balance"] == 8.3
        assert not any(item["id"] == SWORD for item in run.packets(E.INVENTORY_UPDATED)[-1]["inventory"])
        assert [
            p["sound_name"]
            for p in run.packets(E.PLAY_SOUND)
            if p["sound_name"] in {"action_enter_mode_trade", "action_sell_item"}
        ] == ["action_enter_mode_trade", "action_sell_item"]

        run.stt.transcript = "I'm done trading."
        exit_ = await run.turn("conclude_trade")
        assert not exit_.is_error and json.loads(exit_.output)["status"] == "concluded_trade", exit_.output
        agent = run.session.current_agent
        assert isinstance(agent, ExplorationAgent)
        assert (agent._agent_type, agent._initial_location) == (region, EXCHANGE)
        assert run.session.userdata.pre_trade_agent_type is None
        run.stt.transcript = "Where are we?"
        assert not (await run.turn("query_info", kind="location", target_id=EXCHANGE)).is_error
