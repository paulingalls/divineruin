# proof-family: world
import json
import re
from collections import Counter
from datetime import timedelta, timezone

import pytest
from _prompt_render_fixtures import text_instructions
from acceptance.first_episode_harness import until
from acceptance.gnasher_harness import GnasherHarness
from acceptance.voice_condition_harness import ScenarioModel
from aethos_clock_fixture import schedule_instant
from livekit.agents import AgentSession

import aethos_clock
import db_content_queries
import db_queries
import db_relationship_queries
import traveling_merchant
from background_process import BackgroundProcess
from exploration_agent import ExplorationAgent
from fate_tool_boundary import wrap_tool
from guidance_ladder import QuestObjective
from movement_tools import move_player
from npc_schedule import location_for_schedule
from session_tools import update_npc_disposition

pytestmark = [pytest.mark.pack_acceptance, pytest.mark.asyncio]

MARKET = "accord_market_square"
HALL = "accord_guild_hall"
QUARTERS = "torin_quarters"
TORIN = "guildmaster_torin"


@pytest.mark.parametrize(
    "instant, expected_room",
    [
        (schedule_instant(21, 59), HALL),
        (schedule_instant(22), QUARTERS),
        (schedule_instant(0), QUARTERS),
        (schedule_instant(2, day=3).astimezone(timezone(timedelta(hours=9))), QUARTERS),
        (schedule_instant(6, 59), QUARTERS),
        (schedule_instant(7), HALL),
    ],
)
async def test_torin_is_in_exactly_one_room(reset_db_pool, set_aethos_clock, instant, expected_room):
    walk = GnasherHarness()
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
    walk = GnasherHarness()
    try:
        await walk.prepare(location=MARKET, companion=None)
        instant = schedule_instant(10)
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
    walk = GnasherHarness()
    try:
        await walk.prepare(location=forge, companion=None)
        location = await db_content_queries.get_location(forge)
        assert location is not None
        instants = iter((schedule_instant(17, 59),))
        night = schedule_instant(18)
        mentor = await db_content_queries.get_npc("mentor_brannock_forgemaster")
        assert mentor is not None
        async with AgentSession(llm=walk.model, userdata=walk.sd) as session:
            await session.start(ExplorationAgent())
            background = BackgroundProcess(session, walk.sd)
            monkeypatch.setattr(aethos_clock, "now", lambda: next(instants, night))
            await background.refresh_companion_context()
            prompt = session.current_agent.instructions
        assert isinstance(prompt, str)
        assert f"CURRENT SCENE — {location['name']} (dusk)\n{location['description']}" in prompt
        address = next(line for line in prompt.splitlines() if line.strip().startswith("address:"))
        assert mentor["name"] in address
    finally:
        await walk.close()


@pytest.mark.parametrize("hour, returns", [(23, "tomorrow at 07:00"), (2, "today at 07:00"), (10, None)])
async def test_guild_hall_whereabouts(reset_db_pool, set_aethos_clock, hour, returns):
    walk = GnasherHarness()
    try:
        await walk.prepare(
            location=MARKET, companion=None, tools=[wrap_tool(move_player), wrap_tool(update_npc_disposition)]
        )
        set_aethos_clock(schedule_instant(hour))
        if hour == 23:
            remote = await walk.command("query_info", {"kind": "npc", "target_id": TORIN})
            assert remote["current_location"] == {"id": QUARTERS, "name": "Torin's Quarters"}
            assert "returns_at" not in remote
            neris = await walk.command("query_info", {"kind": "npc", "target_id": "traveling_merchant"})
            assert neris["current_location"] is None and "returns_at" not in neris
        market = await walk.command("enter_location", {"location_id": MARKET})
        destination = market["location"]["exits"]["north"]["destination"]
        assert destination == HALL
        hall = await db_content_queries.get_location(HALL)
        assert hall is not None
        market_header = f"CURRENT SCENE — {market['location']['name']} ("
        hall_header = f"CURRENT SCENE — {hall['name']} ("
        async with AgentSession(llm=ScenarioModel([]), userdata=walk.sd) as session:
            await session.start(ExplorationAgent())
            agent = session.current_agent
            await until(lambda: market_header in text_instructions(agent))
            scene = await walk.command("move_player", {"destination_id": destination})
            await until(
                lambda: hall_header in text_instructions(agent),
                lambda: f"Applied prompt never reached {hall_header}",
            )
            assert market_header not in text_instructions(agent)
            player = await db_queries.get_player(walk.players[0])
            assert player is not None and player["location_id"] == HALL
            explicit = await walk.command("enter_location", {"location_id": HALL})
            assert explicit["away_npcs"] == scene["away_npcs"]
            away_lines = [
                line
                for line in text_instructions(session.current_agent).splitlines()
                if line.strip().startswith("Away:")
            ]
        torin = [npc for npc in scene["away_npcs"] if npc["id"] == TORIN]
        if returns is None:
            assert TORIN in {npc["id"] for npc in scene["npcs"]}
            assert not torin and not away_lines
        else:
            assert torin == [
                {
                    "id": TORIN,
                    "name": "Guildmaster Torin",
                    "current_location": {"id": QUARTERS, "name": "Torin's Quarters"},
                    "returns_at": returns,
                }
            ]
            [line] = away_lines
            for expected in (
                "Guildmaster Torin",
                TORIN,
                "Torin's Quarters",
                QUARTERS,
                returns,
                "Guild Master Dara",
                "Investigator Valdris",
            ):
                assert expected in line

        if hour == 23:
            for npc_id, route in [
                (TORIN, ("up",)),
                ("elder_yanna", ("out", "south", "northeast", "north", "west")),
                ("scholar_emris", ("out", "south", "south", "south", "southeast")),
            ]:
                for index, direction in enumerate(route):
                    destination = scene["location"]["exits"][direction]["destination"]
                    if index == len(route) - 1:
                        away = next(npc for npc in scene["away_npcs"] if npc["id"] == npc_id)
                        assert destination == away["current_location"]["id"]
                    scene = await walk.command("move_player", {"destination_id": destination})
                    player = await db_queries.get_player(walk.players[0])
                    assert player is not None and player["location_id"] == destination
                assert npc_id in {npc["id"] for npc in scene["npcs"]}
                receipt = await walk.command(
                    "update_npc_disposition",
                    {
                        "npc_id": npc_id,
                        "delta": 1,
                        "reason": "Helped",
                        "grievance": "none",
                    },
                )
                disposition = await db_relationship_queries.get_npc_disposition(npc_id, walk.players[0])
                assert receipt["new"] == disposition
    finally:
        await walk.close()


@pytest.mark.parametrize("day, returns", [(2, "tomorrow at 06:00"), (5, "in 2 days at 06:00")])
async def test_traveler_returns_at_next_visit(reset_db_pool, set_aethos_clock, day, returns):
    walk = GnasherHarness()
    try:
        await walk.prepare(location="millhaven", companion=None)
        set_aethos_clock(schedule_instant(10, day=day))
        scene = await walk.command("enter_location", {"location_id": "millhaven"})
        [neris] = [npc for npc in scene["away_npcs"] if npc["name"] == "Neris Cartwright"]
        merchant = await db_content_queries.get_npc("traveling_merchant")
        assert merchant is not None
        itinerary = traveling_merchant.parse_itinerary("traveling_merchant", merchant)
        assert itinerary is not None
        instant = schedule_instant(10, day=day)
        opening = traveling_merchant.opening("traveling_merchant", itinerary, instant)
        assert neris["current_location"] is None
        assert neris["returns_at"] == aethos_clock.spoken_time(opening.opens_at, instant) == returns
    finally:
        await walk.close()


async def test_seeded_quest_hints_do_not_place_scheduled_people(reset_db_pool):
    import db

    pool = await db.get_pool()
    npcs = [json.loads(row["data"]) for row in await pool.fetch("SELECT data FROM npcs")]
    rooms = {row["id"]: json.loads(row["data"])["name"] for row in await pool.fetch("SELECT id, data FROM locations")}
    scenes = {row["id"]: json.loads(row["data"]) for row in await pool.fetch("SELECT id, data FROM scenes")}
    people: dict[str, set[str]] = {}
    for npc in npcs:
        stops = set(npc["schedule"].values())
        if len(stops) > 1:
            names = {rooms[stop].lower() for stop in stops}
            nouns = {name.split()[-1] for name in names}
            if any("dockside" in name for name in names):
                nouns.update({"dockside", "docks"})
            people[npc["name"]] = names | nouns

    required_subjects = {
        ("greyvale_anomaly", "stage_2_gather_intel", 3): "Yanna",
        ("greyvale_anomaly", "stage_5_return", 3): "Emris",
        ("investigate_aldric", "stage_2_visit_aldric", 3): "Aldric",
        ("emris_research", "stage_1_assist_research", 3): "Emris",
        ("greyvale_anomaly", "scene_return_to_accord", 1): "Emris",
    }
    checked = set()
    violations = []

    spoken_names = {
        "Guildmaster Torin": "Torin",
        "Elder Yanna": "Yanna",
        "Emris of the Diaspora": "Emris",
        "Investigator Valdris": "Valdris",
        "Grimjaw": "Grimjaw",
        "Aldric": "Aldric",
        "Guild Master Dara": "Dara",
        "Warleader Hessa Stormhand": "Hessa",
        "Forge-Master Doran Ironvein": "Doran",
        "Elder Senna Rootwarden": "Senna",
        "Bosun Marek Saltborn": "Marek",
    }

    def inspect(hint, path):
        for name, places in people.items():
            short = spoken_names[name]
            if not re.search(rf"\b{re.escape(short)}\b", hint, re.IGNORECASE):
                continue
            checked.add(short)
            if required_subjects.get(path) == short:
                del required_subjects[path]
            allowed = (
                {"millhaven"}
                if (path, short) == (("defend_millhaven", "stage_1_assess_defenses", 3), "Yanna")
                else set()
            )
            for place in sorted(places - allowed):
                if re.search(rf"\b{re.escape(place)}\b", hint, re.IGNORECASE):
                    violations.append((path, short, place, hint))

    for row in await pool.fetch("SELECT id, data FROM quests ORDER BY id"):
        quest = json.loads(row["data"])
        for stage, hints in quest.get("global_hints", {}).items():
            objective = QuestObjective(quest, {"id": stage})
            for level in range(1, len(hints) + 1):
                inspect(objective.hint(level), (row["id"], stage, level))
        for entry in quest.get("scene_graph", []):
            scene = scenes[entry["scene_id"]]
            for beat in scene["beats"]:
                for level, hint in enumerate(beat.get("companion_hints", []), 1):
                    inspect(hint, (row["id"], entry["scene_id"], level))
    assert {"Aldric", "Emris", "Torin", "Yanna"} <= checked
    assert not required_subjects
    assert not violations


async def test_itinerary_closes_during_trade(reset_db_pool, set_aethos_clock):
    walk = GnasherHarness()
    try:
        await walk.prepare(location="millhaven", companion=None)
        set_aethos_clock(schedule_instant(19, 59, day=1))
        entry = await walk.command("enter_mode", {"mode": "trade", "encounter_id": ""})
        assert "traveling_merchant" in {npc["id"] for npc in entry["present_npcs"]}
        set_aethos_clock(schedule_instant(20, day=1))
        neris = await walk.command("query_info", {"kind": "npc", "target_id": "traveling_merchant"})
        assert neris["current_location"] is None and neris["returns_at"] == "in 2 days at 06:00"
    finally:
        await walk.close()
