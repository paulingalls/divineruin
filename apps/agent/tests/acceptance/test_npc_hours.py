# proof-family: world
import json
from copy import deepcopy
from unittest.mock import AsyncMock, MagicMock

import pytest
from _prompt_render_fixtures import text_instructions
from acceptance.gnasher_harness import GnasherHarness
from acceptance.merchant_harness import (
    EBB,
    EBB_ROOM,
    EXCHANGE,
    PIP,
    SUPPLY_LANE,
    SaleSession,
    catalog_override,
    fund_merchant,
    merchant_row,
    merchant_scope,
    merchant_session,
    rows,
    stock,
)
from acceptance.npc_schedule_harness import npc_schedule_override
from acceptance.seeds import seed_mentor_training_gates, seed_player, seed_warrior_owning_base
from acceptance.test_durability_e2e import _seed_inventory_item, _set_gold_and_crafting
from aethos_clock_fixture import dial_instant
from sample_fixtures import make_context, published_payloads

import abilities
import ability_variants
import aethos_clock
import db
import db_activity_queries
import db_content_queries
import db_mutations
import db_queries
import db_relationship_queries
import db_training
import mentor_variant_progress
from activity_tools import begin_activity
from background_process import BackgroundProcess
from check_tools import check
from event_bus import EventBus
from fate_tool_boundary import wrap_tool
from hollowed_hallucinations import HallucinationSelections
from merchant_agent import MerchantAgent
from movement_tools import move_player
from recipe_tools import learn
from repair_item import repair_item
from session_tools import update_npc_disposition
from warm_layer import gather_warm_layer
from weather import location_weather

pytestmark = pytest.mark.asyncio

SMITH = "fixture_artisan"
SMITHY = "fixture_smithy"
MENTOR = "fixture_mentor"
YARD = "fixture_training_yard"
QUAY = "fixture_quay"
SWORD = "shortsword_basic"
BASE = "warrior_cleaving_blow"
VARIANT = "fixture_wide_swing"


@pytest.fixture
async def moving_npcs(reset_db_pool):
    async with (
        npc_schedule_override(SMITH, {"00:00-12:00": SMITHY, "12:00-24:00": QUAY}),
        npc_schedule_override(MENTOR, {"00:00-12:00": YARD, "12:00-24:00": QUAY}),
    ):
        yield


@pytest.mark.parametrize(
    "tool, args",
    [
        (update_npc_disposition, {"npc_id": SMITH, "delta": 1, "reason": "Helped Ollo", "grievance": "none"}),
        (
            check,
            {
                "roll": {
                    "kind": "social",
                    "npc_id": SMITH,
                    "skill": "persuasion",
                    "difficulty": "easy",
                    "synergy_context": "none",
                }
            },
        ),
    ],
)
async def test_disposition_requires_co_location(moving_npcs, set_aethos_clock, rolls, tool, args):
    walk = GnasherHarness()
    try:
        await walk.prepare(location=SMITHY, companion=None, tools=[wrap_tool(move_player), wrap_tool(tool)])
        pid = walk.players[0]
        set_aethos_clock(13)
        await db_mutations.set_npc_disposition(SMITH, pid, "neutral", "setup")
        disposition_sql = "SELECT data FROM npc_dispositions WHERE npc_id=$1 AND player_id=$2"
        before = await rows(pid), await walk.pool.fetchval(disposition_sql, SMITH, pid)
        bus = walk.sd.event_bus = EventBus()
        packets = published_payloads(walk.sd.room)
        with rolls({20: 20}):
            refusal = await walk.command(tool.__name__, args, error=True)
        assert f"{SMITH} isn't here" in refusal
        assert (await rows(pid), await walk.pool.fetchval(disposition_sql, SMITH, pid)) == before
        assert published_payloads(walk.sd.room) == packets
        assert not bus.drain()

        await walk.command("move_player", {"destination_id": QUAY})
        arrived = await db_queries.get_player(pid)
        assert arrived is not None and arrived["location_id"] == QUAY
        with rolls({20: 20}):
            await walk.command(tool.__name__, args)
        assert await db_relationship_queries.get_npc_disposition(SMITH, pid) == (
            "trusted" if tool is check else "friendly"
        )
    finally:
        await walk.close()


@pytest.mark.parametrize("verb", ["repair_item", "query_info", "begin_activity", "learn"])
async def test_services_require_co_location(moving_npcs, set_aethos_clock, verb):
    walk = GnasherHarness()
    home = YARD if verb == "learn" else SMITHY
    try:
        await walk.prepare(
            location=home,
            companion=None,
            tools=[wrap_tool(tool) for tool in (move_player, repair_item, begin_activity, learn)],
        )
        pid = walk.players[0]
        if verb == "learn":
            await seed_warrior_owning_base(walk.pool, pid, BASE, location_id=home)
            await seed_mentor_training_gates(walk.pool, pid, MENTOR)
            await abilities.load_abilities()
            await ability_variants.load_ability_variants()
        else:
            await _set_gold_and_crafting(walk.pool, pid, 100, "expert")
            await _seed_inventory_item(walk.pool, pid, SWORD, 1)
        args = {
            "repair_item": {"item_id": SWORD, "npc_id": SMITH},
            "query_info": {"kind": "workspaces", "target_id": SMITH},
            "begin_activity": {
                "activity": {"kind": "workspace", "workspace_type": "forge", "npc_id": SMITH, "days": 1}
            },
            "learn": {"kind": "variant", "id": VARIANT},
        }[verb]
        set_aethos_clock(13)
        before = await rows(pid)
        packets = published_payloads(walk.sd.room)
        refusal = await walk.command(verb, args, error=True)
        npc = MENTOR if verb == "learn" else SMITH
        assert f"{npc} isn't here" in refusal
        assert await rows(pid) == before
        assert published_payloads(walk.sd.room) == packets
        assert not await db_activity_queries.get_player_activities(pid)
        assert not await db_training.get_player_training_activities(pid)
        assert await mentor_variant_progress.get_learning_progress(pid, VARIANT, conn=walk.pool) is None
        assert not await walk.pool.fetchval("SELECT count(*) FROM workspace_rentals WHERE player_id=$1", pid)

        if verb in ("repair_item", "learn"):
            await walk.command("move_player", {"destination_id": QUAY})
            arrived = await db_queries.get_player(pid)
            assert arrived is not None and arrived["location_id"] == QUAY
        else:
            next_day = aethos_clock.aethos_day(aethos_clock.now()) + 1
            set_aethos_clock(aethos_clock.dial_instant(next_day, 10 * 60))
        result = await walk.command(verb, args)
        if verb == "repair_item":
            player, inventory = await rows(pid)
            assert player["gold"] < before[0]["gold"]
            assert inventory[SWORD, False]["current_hits"] == 10
        elif verb == "learn":
            assert result["training_started"] == VARIANT
            assert await db_training.get_player_active_training_activities(pid)
        elif verb == "begin_activity":
            assert (await rows(pid))[0]["gold"] < before[0]["gold"]
            assert (
                await walk.pool.fetchval("SELECT workspace_type FROM workspace_rentals WHERE player_id=$1", pid)
                == "forge"
            )
        else:
            assert result["rentable"]
    finally:
        await walk.close()


async def test_trade_refuses_a_quote_in_a_new_session_after_departure(reset_db_pool, set_aethos_clock):
    async with merchant_session(npc=EBB, location=EXCHANGE, held=0, gold=100) as day:
        quoted = await day.purchase(SWORD, EBB, 1)
        assert not quoted.is_error, quoted.output
        quote = json.loads(quoted.output)
        pid = day.player_id
        await day.session.aclose()
        set_aethos_clock(23)

        evening = SaleSession(pid, pid, EXCHANGE)
        try:
            await evening.session.start(MerchantAgent())
            before = await rows(pid), await merchant_row(EBB)
            remote = await evening.purchase(SWORD, EBB, 1, quote["offer_id"])
            assert remote.is_error and f"{EBB} isn't here to trade" in remote.output
            assert (await rows(pid), await merchant_row(EBB)) == before
            room = await db_content_queries.get_location(EBB_ROOM)
            assert room is not None and room["name"] in remote.output
            assert EBB_ROOM in remote.output and "tomorrow at 05:00" in remote.output
            assert not evening.packets
            await evening.restage(EBB_ROOM)
            fresh = await evening.purchase(SWORD, EBB, 1)
            assert not fresh.is_error, fresh.output
            bought = await evening.purchase(SWORD, EBB, 1, json.loads(fresh.output)["offer_id"])
            assert not bought.is_error and json.loads(bought.output)["status"] == "purchased", bought.output
            player, inventory = await rows(pid)
            assert player["gold"] < before[0][0]["gold"]
            assert inventory[SWORD, False]["quantity"] == 1
        finally:
            await evening.session.aclose()


@pytest.mark.parametrize("npc,location,closing", [(EBB, EXCHANGE, 21), (PIP, SUPPLY_LANE, 12)])
async def test_trade_keeps_entry_merchants_until_exit(reset_db_pool, set_aethos_clock, npc, location, closing):
    walk = GnasherHarness()
    async with (
        merchant_scope(npc),
        npc_schedule_override("fixture_guide", {"05:00-21:00": EXCHANGE, "21:00-05:00": QUAY}),
    ):
        try:
            await walk.prepare(location=location, companion=None)
            pid = walk.players[0]
            await _set_gold_and_crafting(walk.pool, pid, 100, "expert")
            set_aethos_clock(aethos_clock.dial_instant(2, closing * 60 - 1))
            await fund_merchant(npc, 100 if npc == EBB else 0, current_inventory={SWORD: 1} if npc == EBB else {})
            if npc == PIP:
                await db_mutations.set_npc_disposition(npc, pid, "friendly", "setup")
                await stock(pid, SWORD, 1)
            entry = await walk.command("enter_mode", {"mode": "trade", "encounter_id": ""})
            assert npc in {row["id"] for row in entry["present_npcs"]}
            request = {"npc_id": npc, "item_id": SWORD, "quantity": 1}
            if npc == EBB:
                quote = await walk.command("purchase_item", request)
            set_aethos_clock(aethos_clock.dial_instant(2, closing * 60))

            if npc == PIP:
                async with catalog_override(SWORD, value_base=90):
                    offer = await walk.command("sell_item", request)
                    option = next(option for option in offer["options"] if option["kind"] == "consignment")
                    consigned = await walk.command("sell_item", {**request, "offer_id": option["offer_id"]})
                    assert consigned["status"] == "consigned"
                    ledger = await walk.command("query_merchant_ledger", {"npc_id": npc})
                    [pending] = ledger["entries"]
                    assert (pending["consignment_id"], pending["status"]) == (consigned["consignment_id"], "pending")
                    refusal = await walk.command(
                        "collect_consignment", {"npc_id": npc, "consignment_id": pending["consignment_id"]}, error=True
                    )
                    assert "That consignment has not sold yet." in refusal
                return

            background = BackgroundProcess(walk.session, walk.sd)
            await background.refresh_companion_context()
            held = await walk.command("query_info", {"kind": "npc", "target_id": npc})
            assert held["current_location"]["id"] == EXCHANGE and "returns_at" not in held
            holding = next(
                line for line in text_instructions(walk.session.current_agent).splitlines() if "Away:" in line
            )
            assert npc not in holding and "fixture_guide" in holding and QUAY in holding
            guide = await walk.command("purchase_item", {**request, "npc_id": "fixture_guide"}, error=True)
            assert "fixture_guide isn't here to trade" in guide

            bought = await walk.command("purchase_item", {**request, "offer_id": quote["offer_id"]})
            assert bought["status"] == "purchased"
            player, inventory = await rows(pid)
            assert player["gold"] < 100
            assert inventory[SWORD, False]["quantity"] == 1
            browse = await walk.command("query_merchant_inventory", {"npc_id": npc, "item_name": ""})
            assert browse["npc_id"] == npc
            sold = await walk.command("sell_item", request)
            assert sold["status"] == "sold"
            assert (SWORD, False) not in (await rows(pid))[1]

            before = await rows(pid), await merchant_row(npc), await merchant_row(PIP)
            other = await walk.command("purchase_item", {**request, "npc_id": PIP}, error=True)
            assert f"{PIP} isn't here to trade" in other
            pip = await walk.command("query_info", {"kind": "npc", "target_id": PIP})
            assert pip["current_location"]["id"] != EXCHANGE
            for room in (SMITHY, EXCHANGE):
                await db_mutations.update_player_location(pid, room, conn=walk.pool)
                walk.sd.location_id = room
                if room == SMITHY:
                    remote = await walk.command("purchase_item", request, error=True)
                    assert f"{npc} isn't here to trade" in remote
                    assert EBB_ROOM in remote and "back" not in remote
                    elsewhere = await walk.command("query_info", {"kind": "npc", "target_id": npc})
                    assert elsewhere["current_location"]["id"] == EBB_ROOM

            assert (await walk.command("conclude_trade", {}))["status"] == "concluded_trade"
            await background.refresh_companion_context()
            away = await walk.command("query_info", {"kind": "npc", "target_id": npc})
            assert away["current_location"]["id"] == EBB_ROOM and away["returns_at"] == "tomorrow at 05:00"
            after = next(line for line in text_instructions(walk.session.current_agent).splitlines() if "Away:" in line)
            assert npc in after and EBB_ROOM in after and away["returns_at"] in after
            reopened = await walk.command("enter_mode", {"mode": "trade", "encounter_id": ""})
            assert npc not in {row["id"] for row in reopened["present_npcs"]}
            closed = await walk.command("purchase_item", {**request, "offer_id": quote["offer_id"]}, error=True)
            assert f"{npc} isn't here to trade" in closed
            assert (await rows(pid), await merchant_row(npc), await merchant_row(PIP)) == before
        finally:
            await walk.close()


async def test_schedule_gap_reports_next_slot_without_a_place(reset_db_pool, set_aethos_clock):
    walk = GnasherHarness()
    try:
        async with npc_schedule_override(SMITH, {"05:00-11:00": SMITHY, "11:00-12:00": QUAY, "15:00-20:00": SMITHY}):
            await walk.prepare(location=SMITHY, companion=None)
            set_aethos_clock(13)
            scene = await walk.command("enter_location", {"location_id": SMITHY})
            [away] = [npc for npc in scene["away_npcs"] if npc["id"] == SMITH]
            assert away["current_location"] is None and away["returns_at"] == "today at 15:00"
    finally:
        await walk.close()


@pytest.mark.parametrize(
    ("overlay", "band"),
    [
        ({"danger_level_add": 1}, "dangerous"),
        ({"danger_level_add": 4}, "extreme"),
        ({"danger_level_add": -2}, "safe"),
        ({"danger_level_add": 1, "danger_level": 0}, "safe"),
    ],
)
async def test_warm_scene_applies_night_danger(
    reset_db_pool: str, overlay: dict[str, int], band: str, set_aethos_clock, monkeypatch
) -> None:
    set_aethos_clock(22)
    await db.get_pool()
    quay = await db_content_queries.get_location("fixture_quay")
    assert quay is not None
    night = {**quay["conditions"]["time_night"], **overlay}
    location = {**quay, "conditions": {**quay["conditions"], "time_night": night}}
    original = deepcopy(location)
    monkeypatch.setattr(db_content_queries, "get_location", AsyncMock(return_value=location))
    sd = make_context("traveler", location_id=QUAY).userdata
    result = await gather_warm_layer(sd, "traveler", object(), HallucinationSelections())
    assert result is not None
    prompt = result.text
    (scene,) = (line for line in prompt.splitlines() if line.startswith("SCENE — "))
    assert scene.endswith(f" | danger: {band}"), scene
    assert location == original


async def test_warm_scene_uses_one_night_instant(reset_db_pool, monkeypatch):
    pool = await db.get_pool()
    player = await seed_player(pool, player_id="warm_night_walker", location_id=QUAY)
    night = dial_instant(22)
    quay = await db_content_queries.get_location(QUAY)
    assert quay is not None
    night_weather = location_weather(quay, night)["weather"]
    daytime = next(
        instant
        for day in range(102, 116)
        if location_weather(quay, instant := dial_instant(12, day=day))["weather"] != night_weather
    )
    now = MagicMock(side_effect=[night, daytime])
    guide = "fixture_guide"
    await pool.execute(
        "INSERT INTO npc_dispositions (npc_id, player_id, data, updated_at) VALUES ($1,$2,$3,$4)",
        guide,
        player,
        json.dumps({"disposition": "hostile"}),
        night - 14 * aethos_clock.world_clock().real_day + (daytime - night) / 2,
    )
    try:
        async with (
            npc_schedule_override(guide, {"00:00-24:00": QUAY}),
            npc_schedule_override(SMITH, {"00:00-18:00": QUAY, "18:00-24:00": SMITHY}),
        ):
            monkeypatch.setattr(aethos_clock, "now", now)
            sd = make_context(player, location_id=QUAY).userdata
            result = await gather_warm_layer(sd, player, object(), HallucinationSelections())
        assert result is not None
        assert "CURRENT SCENE — Spindle Quay (night)" in result.text
        assert quay["conditions"]["time_night"]["description_override"] in result.text
        assert f"SCENE — night | ambient: wind_ruins | weather: {night_weather}" in result.text
        address = next(line for line in result.text.splitlines() if "  address:" in line)
        away = next(line for line in result.text.splitlines() if "  Away:" in line)
        assert "Neri" in address and "— hostile" in address
        assert "Ollo" in away and "Ollo" not in address
        now.assert_called_once()
    finally:
        await pool.execute("DELETE FROM npc_dispositions WHERE player_id=$1", player)
        await pool.execute("DELETE FROM players WHERE player_id=$1", player)
