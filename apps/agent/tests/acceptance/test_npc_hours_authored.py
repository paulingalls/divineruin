import json
from collections import Counter
from datetime import timedelta, timezone

import pytest
from acceptance.mawling_harness import MawlingHarness
from livekit.agents import AgentSession

import aethos_clock
import db_content_queries
import db_queries
import traveling_merchant
from background_process import BackgroundProcess
from exploration_agent import ExplorationAgent
from fate_tool_boundary import wrap_tool
from movement_tools import move_player
from npc_schedule import location_for_schedule

pytestmark = [pytest.mark.pack_acceptance, pytest.mark.asyncio]

MARKET = "accord_market_square"
HALL = "accord_guild_hall"
QUARTERS = "torin_quarters"
TORIN = "guildmaster_torin"


def at(hour, minute=0, *, day=2):
    if hour < aethos_clock.world_clock().day_start_hour:
        hour += 24
    return aethos_clock.dial_instant(day, hour * 60 + minute)


@pytest.mark.parametrize(
    "instant, expected_room",
    [
        (at(21, 59), HALL),
        (at(22), QUARTERS),
        (at(0), QUARTERS),
        (at(2, day=3).astimezone(timezone(timedelta(hours=9))), QUARTERS),
        (at(6, 59), QUARTERS),
        (at(7), HALL),
    ],
)
async def test_torin_is_in_exactly_one_room(reset_db_pool, set_aethos_clock, instant, expected_room):
    walk = MawlingHarness()
    try:
        await walk.prepare(location=MARKET, companion=None, tools=[wrap_tool(move_player)])
        schedule = await walk.pool.fetchval("SELECT data->'schedule' FROM npcs WHERE id=$1", TORIN)
        assert json.loads(schedule) == {"07:00-22:00": HALL, "22:00-07:00": QUARTERS}
        set_aethos_clock(instant)
        actual = []
        for room in (HALL, QUARTERS):
            scene = await walk.command("move_player", {"destination_id": room})
            player = await db_queries.get_player(walk.players[0])
            assert player is not None and player["location_id"] == room
            actual.extend(room for npc in scene["npcs"] if npc["id"] == TORIN)
        assert actual == [expected_room]
    finally:
        await walk.close()


async def test_each_on_duty_npc_appears_once_in_the_seeded_world(reset_db_pool, set_aethos_clock):
    walk = MawlingHarness()
    try:
        await walk.prepare(location=MARKET, companion=None)
        instant = at(10)
        set_aethos_clock(instant)
        expected = Counter()
        for row in await walk.pool.fetch("SELECT id, data FROM npcs"):
            npc_id, npc = row["id"], json.loads(row["data"])
            room = location_for_schedule(npc["schedule"], instant)
            if room is None:
                continue
            itinerary = traveling_merchant.parse_itinerary(npc_id, npc)
            if itinerary is not None:
                slot = traveling_merchant.opening(npc_id, itinerary, instant)
                if not traveling_merchant.is_present(itinerary, slot, room, instant):
                    continue
            expected[npc_id, room] += 1
        assert expected
        locations = await walk.pool.fetch("SELECT id FROM locations ORDER BY id")
        for _ in range(2):
            actual = Counter()
            for row in locations:
                room = row["id"]
                scene = await walk.command("enter_location", {"location_id": room})
                actual.update((npc["id"], room) for npc in scene["npcs"])
            assert actual == expected
    finally:
        await walk.close()


async def test_warm_rebuild_uses_one_instant_for_period_and_npcs(reset_db_pool, monkeypatch):
    forge = "accord_forge"
    walk = MawlingHarness()
    try:
        await walk.prepare(location=forge, companion=None)
        location = await db_content_queries.get_location(forge)
        assert location is not None
        instants = iter((at(17, 59),))
        night = at(18)
        mentor = await db_content_queries.get_npc("mentor_keldaran_forgemaster")
        assert mentor is not None
        async with AgentSession(llm=walk.model, userdata=walk.sd) as session:
            await session.start(ExplorationAgent())
            background = BackgroundProcess(session, walk.sd)
            monkeypatch.setattr(aethos_clock, "now", lambda: next(instants, night))
            await background.refresh_companion_context()
            prompt = session.current_agent.instructions
        assert isinstance(prompt, str)
        assert f"CURRENT SCENE — {location['name']} (dusk)\n{location['description']}" in prompt
        assert mentor["name"] in prompt
    finally:
        await walk.close()
