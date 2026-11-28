import json
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path

import pytest
from acceptance.first_episode_harness import episode, until
from acceptance.merchant_harness import (
    GRIMJAW,
    SWORD,
    catalog_override,
    fund_merchant,
    merchant_row,
    merchant_scope,
    merchant_session,
    rows,
)
from livekit.agents.llm import FunctionCallOutput

import event_types as E
from creation_rules import build_character_data
from db_inventory_snapshot import get_inventory_snapshot
from db_mutations import add_inventory_item, create_player, set_player_flag

FENCE = "dockside_fence_nella"
DOCKS = "accord_dockside"
POTION = "healing_potion_minor"


async def marked_selectors(
    turn: Callable[..., Awaitable[FunctionCallOutput]], player_id: str, item_id: str, quantity: int
) -> dict[str | None, str]:
    for mark in ("thornwatch", "", "accord_guild"):
        await add_inventory_item(player_id, item_id, quantity, tainted=False, stolen_from=mark)
    inventory = await turn("query_info", kind="inventory")
    return {
        item["stolen_from"]: item["transact_item_id"]
        for item in json.loads(inventory.output)["items"]
        if item["id"] == item_id
    }


async def sale_state(player_id: str, npc: str) -> tuple:
    return await rows(player_id), await get_inventory_snapshot(player_id), await merchant_row(npc)


async def test_spoken_discovery_and_exact_settlement(
    livekit_server: dict[str, str], reset_db_pool: str, tmp_path: Path
) -> None:
    async def prepare(pid: str) -> None:
        data = build_character_data("Vale", "human", "warrior", "kaelen", "", created_at=datetime.now(UTC))
        await create_player(pid, None, dict(data, session_count=7, location_id=DOCKS, gold=7))
        await set_player_flag(pid, "onboarding_beat", 5)
        await add_inventory_item(pid, POTION, 2, tainted=False)

    async with (
        merchant_scope(FENCE),
        episode(livekit_server, tmp_path, prepare=prepare, initial_agent="ExplorationAgent") as run,
    ):
        run.stt.transcript = "Who buys stolen goods here?"
        entry = await run.turn("enter_mode", mode="trade", encounter_id="")
        buyer = next(npc for npc in json.loads(entry.output)["present_npcs"] if npc["id"] == FENCE)
        assert buyer == {"id": FENCE, "name": "Nella", "voice_id": "ROLE_FENCE", "buys": "stolen goods"}
        selectors = await marked_selectors(run.turn, run.player_id, POTION, 2)
        assert run.instructed(json.dumps(buyer)[1:-1])

        await fund_merchant(FENCE, 450)
        before = await sale_state(run.player_id, FENCE)
        args = {"item_id": selectors["thornwatch"], "npc_id": FENCE, "quantity": 2}
        run.stt.transcript = "What will Nella pay for the two potions stolen from Thornwatch?"
        offered = await run.turn("sell_item", **args, offer_id="")
        offer = json.loads(offered.output)
        assert offer["status"] == "offer" and offer["quoted_total_price_sp"] == 6
        (option,) = offer["options"]
        assert (option["kind"], option["total_price_sp"], option["quantity"]) == ("full", 6, 2)
        assert option["offer_id"] and await sale_state(run.player_id, FENCE) == before
        assert not run.packets(E.CURRENCY_GAINED) and not run.packets(E.INVENTORY_UPDATED)
        assert run.instructed("voice the options and silver amounts aloud")

        run.stt.transcript = "Yes, I'll take six silver."
        sold = json.loads((await run.turn("sell_item", **args, offer_id=option["offer_id"])).output)
        assert (sold["status"], sold["unit_price_sp"], sold["total_price_sp"]) == ("sold", 3, 6)
        await until(lambda: run.packets(E.CURRENCY_GAINED) and run.packets(E.INVENTORY_UPDATED))
        (player, _), inventory, merchant = await sale_state(run.player_id, FENCE)
        assert inventory["inventory"] == [
            item
            for item in before[1]["inventory"]
            if not (item["id"] == POTION and item["stolen_from"] == "thornwatch")
        ]
        assert player["gold"] == run.packets(E.CURRENCY_GAINED)[-1]["new_balance"] == 7.6
        assert run.packets(E.INVENTORY_UPDATED)[-1] == {"type": E.INVENTORY_UPDATED, **inventory}
        assert merchant and (merchant[0]["current_gold_sp"], merchant[0]["buyback_history"]) == (444, {POTION: 2})
        settled = await sale_state(run.player_id, FENCE)
        assert (await run.turn("sell_item", **args, offer_id=option["offer_id"])).is_error
        assert await sale_state(run.player_id, FENCE) == settled
        assert json.loads((await run.turn("conclude_trade")).output)["status"] == "concluded_trade"


@pytest.mark.parametrize(
    "cash,bought,count,mark,value,kind,payment,reason",
    [
        (450, 0, 1, "", 13, "full", 4, ""),
        (450, 0, 1, None, 13, "", 0, "only buys stolen goods"),
        (450, 0, 1, "thornwatch", 1, "", 0, "less than a silver"),
        (2, 0, 1, "thornwatch", 13, "partial", 2, ""),
        (0, 0, 1, "thornwatch", 13, "", 0, "out of coin"),
        (450, 2, 1, "thornwatch", 84, "discount", 13, ""),
        (450, 1, 2, "thornwatch", 13, "", 0, "only buy 1 more"),
    ],
)
async def test_fence_terms(
    reset_db_pool: str,
    cash: int,
    bought: int,
    count: int,
    mark: str | None,
    value: int,
    kind: str,
    payment: int,
    reason: str,
) -> None:
    async with (
        catalog_override(POTION, value_base=value) if value != 13 else nullcontext(),
        merchant_session(location=DOCKS, npc=FENCE, item=POTION, disposition="trusted") as sale,
    ):
        selectors = await marked_selectors(sale.command, sale.player_id, POTION, 2)
        await fund_merchant(FENCE, 450, current_gold_sp=cash, buyback_history={POTION: bought})
        before = await sale_state(sale.player_id, FENCE)
        offered = await sale.sell(selectors[mark], FENCE, count)
        assert await sale_state(sale.player_id, FENCE) == before and not sale.publications
        if reason:
            assert reason in offered.output and (offered.is_error or json.loads(offered.output)["status"] == "refused")
            return

        (option,) = json.loads(offered.output)["options"]
        assert (option["kind"], option["total_price_sp"]) == (kind, payment)
        sold = json.loads((await sale.sell(selectors[mark], FENCE, count, option["offer_id"])).output)
        assert (sold["status"], sold["total_price_sp"]) == ("sold", payment)
        (_, _), inventory, merchant = await sale_state(sale.player_id, FENCE)
        assert {i["stolen_from"]: i["slot_info"]["quantity"] for i in inventory["inventory"] if i["id"] == POTION} == {
            key: 2 - (key == mark) for key in selectors
        }
        assert merchant and (merchant[0]["current_gold_sp"], merchant[0]["buyback_history"]) == (
            cash - payment,
            {POTION: bought + count},
        )
        if kind == "discount":
            exhausted = json.loads((await sale.sell(selectors[mark], FENCE, count)).output)
            assert exhausted["status"] == "refused" and "until dawn" in exhausted["reason"]


async def test_ordinary_buyer_refuses_marked_selector(reset_db_pool: str) -> None:
    async with merchant_session() as sale:
        selectors = await marked_selectors(sale.command, sale.player_id, SWORD, 2)
        before = await sale_state(sale.player_id, GRIMJAW)
        refused = await sale.sell(selectors["thornwatch"], GRIMJAW, 1)
        assert refused.is_error and "fence" in refused.output
        assert await sale_state(sale.player_id, GRIMJAW) == before and not sale.publications
