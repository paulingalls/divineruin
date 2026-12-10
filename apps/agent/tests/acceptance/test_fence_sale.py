import json
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import asyncpg
import pytest
from _zhael_fate_fixtures import game_tools
from acceptance._capstone_helpers import _d20
from acceptance.first_episode_harness import episode, until
from acceptance.merchant_harness import (
    catalog_override,
    fund_merchant,
    merchant_row,
    merchant_scope,
    merchant_session,
    rows,
)
from acceptance.quick_fingers_harness import FingersFight
from acceptance.quick_fingers_harness import fingers as fingers
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory
from livekit.agents.llm import FunctionCallOutput
from sample_fixtures import published_payloads

import db
import db_mutations_reputation
import db_queries
import event_types as E
from attribute_increase_persistence import patch_player
from check_tools import check
from conditions import apply_condition
from creation_rules import build_character_data
from db_inventory_snapshot import get_inventory_snapshot
from db_mutations import add_inventory_item, create_player, set_player_flag, update_player_location
from db_mutations_conditions import read_player_conditions, save_player_conditions
from session_data import CompanionState

pytestmark = pytest.mark.shipped_pack_pending

FENCE = "dockside_fence_nella"
DOCKS = "accord_dockside"
POTION = "healing_potion_minor"
FENCE_CLAUSE = "aelora_fence_prices"
KAELEN = {"patron": "kaelen", "level": 0, "max": 100}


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
    pool = await db.get_pool()
    reputation = await pool.fetch(
        "SELECT faction_id, data FROM player_reputation WHERE player_id=$1 ORDER BY faction_id", player_id
    )
    return await rows(player_id), await get_inventory_snapshot(player_id), await merchant_row(npc), reputation


def assert_detection(sold: dict, packets: list[dict], roll: int, modifier: int, loss: int) -> None:
    detection = sold["detection"]
    expected = dict(
        skill="deception",
        roll=roll,
        modifier=modifier,
        total=roll + modifier,
        dc=12,
        success=loss == 0,
        detected=loss != 0,
        faction_id="thornwatch",
        reputation_change=loss,
    )
    assert {key: detection[key] for key in expected} == expected
    (dice,) = [packet for packet in packets if packet["type"] == E.DICE_ROLL]
    assert dice["roll_type"] == "fence_detection" and {key: dice[key] for key in expected} == expected
    assert [packet["type"] for packet in packets].index(E.INVENTORY_UPDATED) < packets.index(dice)


async def honest_hustle(world: SimpleNamespace, patron: str, archetype: str, unit: int, clause: str | None) -> None:
    item = "arrows_flaming"
    async with merchant_session(location=DOCKS, npc=FENCE, item=item, held=0) as sale:
        await patch_player(
            sale.player_id,
            {"class": archetype, "divine_favor": {"patron": patron, "level": 40, "max": 100}},
            conn=world.pool,
        )
        selectors = await marked_selectors(sale.command, sale.player_id, item, 2)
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


ELIGIBLE = ("aelora", "rogue", 7, FENCE_CLAUSE)
SCENARIOS = {FENCE_CLAUSE: ("sale_pricing:fence_quote", honest_hustle, [ELIGIBLE])}


@pytest.mark.parametrize(
    "patron,archetype,unit,clause",
    [ELIGIBLE, ("kaelen", "rogue", 6, None), ("aelora", "warrior", 6, None)],
)
async def test_honest_hustle(reset_db_pool: str, patron: str, archetype: str, unit: int, clause: str | None) -> None:
    await honest_hustle(SimpleNamespace(pool=await db.get_pool()), patron, archetype, unit, clause)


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
        other = {**args, "item_id": selectors["accord_guild"], "offer_id": option["offer_id"]}
        assert json.loads((await run.turn("sell_item", **other)).output)["status"] == "offer"
        assert await sale_state(run.player_id, FENCE) == before
        assert not run.packets(E.CURRENCY_GAINED) and not run.packets(E.INVENTORY_UPDATED)
        assert run.instructed("voice the options and silver amounts aloud")

        run.stt.transcript = "Yes, I'll take six silver."
        with patch("check_resolution.dice_roll", return_value=_d20(16)):
            sold = json.loads((await run.turn("sell_item", **args, offer_id=option["offer_id"])).output)
        assert (sold["status"], sold["unit_price_sp"], sold["total_price_sp"]) == ("sold", 3, 6)
        await until(lambda: run.packets(E.CURRENCY_GAINED) and run.packets(E.INVENTORY_UPDATED))
        (player, _), inventory, merchant, _ = await sale_state(run.player_id, FENCE)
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
        (450, 2, 1, "thornwatch", 84, "discount", 13, ""),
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
        with patch("check_resolution.dice_roll", return_value=_d20(16)) as roll:
            sold = json.loads((await sale.sell(selectors[mark], FENCE, count, option["offer_id"])).output)
        assert (sold["status"], sold["total_price_sp"]) == ("sold", payment)
        (_, _), inventory, merchant, reputation = await sale_state(sale.player_id, FENCE)
        if mark == "":
            assert reputation == before[3] and "detection" not in sold
            assert all(packet["type"] != E.DICE_ROLL for packet in sale.packets)
            roll.assert_not_called()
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


@pytest.mark.parametrize("fingers", [{"encounter": "ashmark_patrol", "foe": "ashmark_soldier_1"}], indirect=True)
async def test_only_accepted_stolen_potion_sale_is_detected(fingers: FingersFight) -> None:
    await fingers.declare(fingers.attack("steal"))
    with patch("combat_quick_fingers.dice.roll", return_value=_d20(2)):
        stolen = (await fingers.swing(11, 17))["quick_fingers"]["stolen"]
    pid, session = fingers.actor, fingers.sd
    assert (stolen["item_id"], stolen["stolen_from"]) == (POTION, "thornwatch")
    await fingers.command("end_combat", {"outcome": "fled"})
    await update_player_location(pid, DOCKS)
    session.location_id = DOCKS
    await fingers.set_player(skill_tiers={"deception": "untrained"}, divine_favor=KAELEN)
    async with merchant_scope(FENCE):
        await fingers.command("enter_mode", {"mode": "trade", "encounter_id": ""})
        await fund_merchant(FENCE, 450)
        inventory = await fingers.command("query_info", {"kind": "inventory"})
        (stack,) = [row for row in inventory["items"] if row["stolen_from"] == "thornwatch"]
        args = dict(item_id=stack["transact_item_id"], npc_id=FENCE, quantity=stolen["quantity"])
        prior_packets = len(published_payloads(session.room))
        before = await sale_state(pid, FENCE)
        with patch("check_resolution.dice_roll", return_value=_d20(11)) as roll:
            quote = await fingers.command("sell_item", args)
            assert await sale_state(pid, FENCE) == before
            await add_inventory_item(pid, "wolf_pelt", 1, tainted=False)
            before = await sale_state(pid, FENCE)
            stale = await fingers.command("sell_item", {**args, "offer_id": quote["options"][0]["offer_id"]})
            assert stale["status"] == "offer" and await sale_state(pid, FENCE) == before
            roll.assert_not_called()
            assert not published_payloads(session.room)[prior_packets:]
            confirmation = {**args, "offer_id": stale["options"][0]["offer_id"]}
            sold = await fingers.command("sell_item", confirmation)
            assert sold["status"] == "sold" and sold["quantity"] == stolen["quantity"]
            settled = await sale_state(pid, FENCE)
            await fingers.command("sell_item", confirmation, error=True)
            assert await sale_state(pid, FENCE) == settled
            roll.assert_called_once()
        assert_detection(sold, published_payloads(session.room)[prior_packets:], 11, 0, -3)
        reputation = json.loads(next(row["data"] for row in settled[3] if row["faction_id"] == "thornwatch"))
        old = next((json.loads(row["data"])["value"] for row in before[3] if row["faction_id"] == "thornwatch"), 0)
        assert reputation["value"] == old - 3
        assert all(part in reputation["reason"] for part in ("fence sale", FENCE, POTION))
        assert (POTION, False, "thornwatch") not in await fingers.inventory()


@pytest.mark.parametrize(
    "inspired, hearthkeeper, bonus",
    [(False, False, 0), (True, False, 2), (False, True, 1)],
    ids=["base", "inspired", "hearthkeepers-bond"],
)
async def test_unnoticed_fence_sale_matches_live_deception(
    reset_db_pool: str, inspired: bool, hearthkeeper: bool, bonus: int
) -> None:
    async with merchant_session(location=DOCKS, npc=FENCE, item=POTION, held=0) as sale:
        pid = sale.player_id
        favor = {**KAELEN, "patron": "aelora"} if hearthkeeper else KAELEN
        await patch_player(pid, {"attributes": {"charisma": 14}, "divine_favor": favor}, conn=await db.get_pool())
        if hearthkeeper:
            sale.data.companion = CompanionState(id="companion_kael", name="Kael")
        selector = (await marked_selectors(sale.command, pid, POTION, 1))["thornwatch"]
        await fund_merchant(FENCE, 450)
        offer = json.loads((await sale.sell(selector, FENCE, 1)).output)
        active = apply_condition([], "inspired", source="ally") if inspired else []
        await save_player_conditions(pid, active)
        face = 10 - bonus
        with (
            patch("check_resolution.dice_roll", return_value=_d20(face)),
            patch("condition_bonus.dice_roll", return_value=SimpleNamespace(total=2)),
        ):
            live = await game_tools(sale.data, check)(
                "check",
                roll={
                    "kind": "skill",
                    "skill": "deception",
                    "difficulty": "easy",
                    "synergy_context": "none",
                    "context_description": "Keep a straight face",
                    "hearing_only": False,
                },
            )
            await save_player_conditions(pid, active)
            sale.packets.clear()
            sold = json.loads((await sale.sell(selector, FENCE, 1, offer["options"][0]["offer_id"])).output)
        assert sold["status"] == "sold" and live["modifier"] == 2 + bonus
        assert_detection(sold, sale.packets, face, live["modifier"], 0)
        assert "unnoticed" in sold["detection"]["narrative_hint"]
        assert await db_queries.get_player_faction_reputation(pid, "thornwatch") is None
        assert await read_player_conditions(pid) == []


async def test_failed_detection_write_rolls_back_fence_sale(
    reset_db_pool: str, caplog: pytest.LogCaptureFixture
) -> None:
    async with merchant_session(location=DOCKS, npc=FENCE, item=POTION, held=0) as sale:
        pid = sale.player_id
        selector = (await marked_selectors(sale.command, pid, POTION, 2))["thornwatch"]
        await fund_merchant(FENCE, 450)
        offer = json.loads((await sale.sell(selector, FENCE, 2)).output)
        write = db_mutations_reputation.adjust_player_faction_reputation
        await write(pid, "thornwatch", 5, "prior incident")
        before = await sale_state(pid, FENCE)

        async def fail_after_write(
            player_id: str, faction: str, delta: int, reason: str, *, conn: asyncpg.Connection | None = None
        ) -> int:
            assert await write(player_id, faction, delta, reason, conn=conn) == 2
            assert await db_queries.get_inventory_item(pid, POTION, stolen_from=faction, conn=conn) is None
            seller = await db_queries.get_player(pid, conn=conn)
            assert seller is not None and seller["gold"] == 7.6
            assert conn is not None
            (row,) = await conn.fetch("SELECT data FROM merchant_state WHERE npc_id=$1", FENCE)
            merchant = json.loads(row["data"])
            assert (merchant["current_gold_sp"], merchant["buyback_history"]) == (444, {POTION: 2})
            raise ConnectionError("injected reputation write failure")

        args = (selector, FENCE, 2, offer["options"][0]["offer_id"])
        with patch("check_resolution.dice_roll", return_value=_d20(1)):
            with patch.object(db_mutations_reputation, "adjust_player_faction_reputation", fail_after_write):
                failed = await sale.sell(*args)
            assert failed.is_error and await sale_state(pid, FENCE) == before and not sale.packets
            assert "injected reputation write failure" in caplog.text
            sold = json.loads((await sale.sell(*args)).output)
        assert sold["status"] == "sold" and sold["quantity"] == 2
        assert await db_queries.get_player_faction_reputation(pid, "thornwatch") == 2
