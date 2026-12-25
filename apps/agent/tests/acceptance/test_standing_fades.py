"""Standing read through the DM's registered scene and NPC tools."""

import json
from datetime import datetime, timedelta

from _kismet_fate_fixtures import game_tools
from acceptance.gnasher_harness import GnasherHarness
from acceptance.merchant_harness import EBB, EXCHANGE, fund_merchant, location_override, merchant_session
from acceptance.test_buy_from_merchant import result
from aethos_clock_fixture import dial_instant
from livekit.agents import AgentSession
from sample_fixtures import published_payloads

import aethos_clock
import db
import event_types as E
from background_process import BackgroundProcess
from check_tools import check
from exploration_agent import ExplorationAgent
from fate_tool_boundary import wrap_tool
from query_tools import query_info
from session_tools import update_npc_disposition

GUIDE = "fixture_guide"
QUAY = "fixture_quay"


async def insert_standing(pool, npc_id: str, player_id: str, standing: str, at: datetime) -> None:
    await pool.execute(
        "INSERT INTO npc_dispositions (npc_id, player_id, data, updated_at) VALUES ($1, $2, $3, $4)",
        npc_id,
        player_id,
        json.dumps({"disposition": standing}),
        at,
    )


async def test_guide_standing_fades_across_scene_question_and_social_check(
    reset_db_pool, set_aethos_clock, monkeypatch, rolls
) -> None:
    world = GnasherHarness()
    try:
        await world.prepare(levels=(3, 3), location=QUAY, companion=None, tools=[wrap_tool(check)])
        anchor = dial_instant(10, minute=13)
        day = aethos_clock.world_clock().real_day
        await insert_standing(world.pool, GUIDE, world.players[0], "trusted", anchor)
        await insert_standing(world.pool, GUIDE, world.players[1], "trusted", anchor + day)
        stored = await read_guide_row(world)
        set_aethos_clock(anchor + 13 * day)
        before = await world.command("query_info", {"kind": "npc", "target_id": GUIDE})
        assert before["disposition"] == "trusted"
        assert "Ollo has a spare." in before["knowledge"]

        expires = anchor + 14 * day
        just_before = expires - timedelta(microseconds=1)
        for expected, at in (("trusted", just_before), ("friendly", expires)):
            async with AgentSession(llm=world.model, userdata=world.sd) as session:
                await session.start(ExplorationAgent())
                bg = BackgroundProcess(session, world.sd)
                instants = iter((at,))
                with monkeypatch.context() as clock:
                    clock.setattr(aethos_clock, "now", lambda reads=instants: next(reads, expires))
                    await bg.refresh_companion_context()
                assert f"Neri (tide guide) — {expected}" in str(session.current_agent.instructions)

        instants = iter((just_before,))
        with monkeypatch.context() as clock:
            clock.setattr(aethos_clock, "now", lambda: next(instants, expires))
            scene = await world.command("enter_location", {"location_id": QUAY})
        assert scene["npcs"][0]["disposition"] == "trusted"

        set_aethos_clock(expires)
        after = await world.command("query_info", {"kind": "npc", "target_id": GUIDE})
        assert after["disposition"] == "friendly", after
        assert "The clapper needs oil." in after["knowledge"]
        assert "Ollo has a spare." not in after["knowledge"]
        scene = await world.command("enter_location", {"location_id": QUAY})
        assert next(npc["disposition"] for npc in scene["npcs"] if npc["id"] == GUIDE) == "friendly"
        with world.sd._bind_authenticated_actor(world.players[1], 1, lambda *_: None):
            guest = await game_tools(world.sd, query_info)("query_info", kind="npc", target_id=GUIDE)
        assert guest["disposition"] == "trusted"
        assert "Ollo has a spare." in guest["knowledge"]

        attempt = {
            "kind": "social",
            "npc_id": GUIDE,
            "skill": "persuasion",
            "difficulty": "moderate",
            "synergy_context": "none",
        }
        with rolls({20: 9}):
            check_receipt = await world.command("check", {"roll": attempt})
        assert (check_receipt["total"], check_receipt["dc"]) == (9, 9)
        assert (check_receipt["previous_disposition"], check_receipt["new_disposition"]) == ("friendly", "friendly")
        assert not any(packet["type"] == E.DISPOSITION_CHANGED for packet in published_payloads(world.sd.room))
        assert await read_guide_row(world) == stored
    finally:
        await world.close()


async def read_guide_row(world: GnasherHarness):
    row = await world.pool.fetchrow(
        "SELECT data, updated_at FROM npc_dispositions WHERE npc_id=$1 AND player_id=$2", GUIDE, world.players[0]
    )
    assert row is not None
    return row


async def test_deed_refreshes_faded_and_capped_standing(reset_db_pool, set_aethos_clock) -> None:
    world = GnasherHarness()
    try:
        await world.prepare(location=QUAY, companion=None, tools=[wrap_tool(update_npc_disposition)])
        anchor = dial_instant(10, minute=13)
        interval = 14 * aethos_clock.world_clock().real_day
        await insert_standing(world.pool, GUIDE, world.players[0], "trusted", anchor)
        set_aethos_clock(anchor + interval)
        before = await read_guide_row(world)
        mark = await world.command(
            "update_npc_disposition",
            {"npc_id": GUIDE, "delta": 0, "reason": "Broke her word", "grievance": "broken_promise"},
        )
        assert (mark["previous"], mark["new"]) == ("friendly", "friendly")
        assert mark["wrongdoing"]["kind"] == "broken_promise"
        assert await read_guide_row(world) == before
        for previous in ("friendly", "trusted"):
            deed = await world.command(
                "update_npc_disposition",
                {"npc_id": GUIDE, "delta": 1, "reason": "Mended the bell", "grievance": "none"},
            )
            assert (deed["previous"], deed["new"]) == (previous, "trusted")
            packet = [
                packet for packet in published_payloads(world.sd.room) if packet["type"] == E.DISPOSITION_CHANGED
            ][-1]
            assert (packet["previous"], packet["new"]) == (previous, "trusted")
            row = await read_guide_row(world)
            assert json.loads(row["data"])["disposition"] == "trusted"
            assert row["updated_at"] > before["updated_at"]
            renewed = row["updated_at"] + interval
            set_aethos_clock(renewed - timedelta(microseconds=1))
            inquire = await world.command("query_info", {"kind": "npc", "target_id": GUIDE})
            assert inquire["disposition"] == "trusted"
            before = row
        set_aethos_clock(renewed)
        inquire = await world.command("query_info", {"kind": "npc", "target_id": GUIDE})
        assert inquire["disposition"] == "friendly"
    finally:
        await world.close()


async def test_purchase_quote_uses_faded_standing(reset_db_pool, set_aethos_clock) -> None:
    anchor = dial_instant(10, minute=13)
    day = aethos_clock.world_clock().real_day
    item = "padded_armor"
    async with (
        location_override(EXCHANGE, personality="scholarly"),
        merchant_session(npc=EBB, location=EXCHANGE, held=0, disposition=None) as session,
    ):
        await fund_merchant(EBB, 600, current_inventory={item: 2})
        await insert_standing(await db.get_pool(), EBB, session.player_id, "trusted", anchor)
        for age, price in ((13, 2), (14, 3)):
            set_aethos_clock(anchor + age * day)
            offer = result(await session.purchase(item, EBB, 1))
            assert (offer["status"], offer["total_price_sp"]) == ("offer", price)


async def test_city_batch_keeps_each_override_and_an_authored_default(reset_db_pool, set_aethos_clock) -> None:
    world = GnasherHarness()
    smithy = "fixture_smithy"
    tierless = "standing_tierless_npc"
    try:
        await world.prepare(location=smithy, companion=None)
        await world.pool.execute(
            "INSERT INTO npcs (id, data) SELECT $1, (data - 'tier') || "
            "jsonb_build_object('id', $1::text, 'name', 'Bero', 'default_disposition', 'unfriendly') "
            "FROM npcs WHERE id='fixture_artisan'",
            tierless,
        )
        anchor = dial_instant(10, minute=13)
        day = aethos_clock.world_clock().real_day
        await insert_standing(world.pool, tierless, world.players[0], "trusted", anchor)
        await insert_standing(world.pool, "fixture_peddler", world.players[0], "hostile", anchor + 7 * day)
        for age, expected in ((7, "trusted"), (14, "friendly")):
            set_aethos_clock(anchor + age * day)
            scene = await world.command("enter_location", {"location_id": smithy})
            standings = {npc["id"]: npc["disposition"] for npc in scene["npcs"]}
            assert standings[tierless] == expected
            assert standings["fixture_peddler"] == "hostile"
            assert standings["fixture_artisan"] == "neutral"
            inquire = await world.command("query_info", {"kind": "npc", "target_id": tierless})
            assert inquire["disposition"] == expected
        async with AgentSession(llm=world.model, userdata=world.sd) as session:
            await session.start(ExplorationAgent())
            await BackgroundProcess(session, world.sd).refresh_companion_context()
            prompt = str(session.current_agent.instructions)
        assert "Bero (blacksmith, bell mender) — friendly" in prompt
        assert "Miri (supply keeper) — hostile" in prompt
        assert "Ollo (blacksmith, bell mender) — neutral" in prompt

        await world.pool.execute(
            "UPDATE npc_dispositions SET data='{}' WHERE npc_id=$1 AND player_id=$2", tierless, world.players[0]
        )
        scene = await world.command("enter_location", {"location_id": smithy})
        assert next(npc["disposition"] for npc in scene["npcs"] if npc["id"] == tierless) == "unfriendly"
        inquire = await world.command("query_info", {"kind": "npc", "target_id": tierless})
        assert inquire["disposition"] == "unfriendly"
    finally:
        await world.close()
        await world.pool.execute("DELETE FROM npcs WHERE id=$1", tierless)
        await (await db.get_redis()).delete(db.content_cache_key(f"npc:{tierless}"))
