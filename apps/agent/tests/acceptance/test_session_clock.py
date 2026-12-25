import asyncio
import re
from datetime import datetime

import pytest
from _kismet_fate_fixtures import game_tools
from _prompt_render_fixtures import text_instructions
from acceptance._livekit_client import CleanupStack
from acceptance.first_episode_harness import _delete_saved_player, episode, prepare_persisted_player, until
from acceptance.gnasher_harness import GnasherHarness
from acceptance.session_limits_harness import ManualClock
from aethos_clock_fixture import dial_instant
from sample_fixtures import published_payloads

import aethos_clock
import background_process
import db_content_queries
import event_types as E
from fate_tool_boundary import wrap_tool
from movement_tools import move_player
from query_tools import query_info

pytestmark = [pytest.mark.pack_acceptance, pytest.mark.asyncio]


@pytest.fixture
def mock_combat_agent_factory():
    yield


MARKET = "accord_market_square"
DOCK = "accord_dockside"
COAST_BREEZE = "A salt breeze whistles past."
COAST_RAIN = "Rain patters, sharp with salt."


async def advance_maintenance(clock: ManualClock) -> None:
    await until(lambda: clock.waiting is not None)
    deadline = clock.now() + background_process.encounter_state.maintenance_interval()
    await clock.advance_to(deadline)
    await until(lambda: clock.waiting is not None and clock.waiting > deadline)


def presentation(location: dict, period: str) -> tuple[str, str, str]:
    if period == "night":
        night = location["conditions"]["time_night"]
        return night["description_override"], night["atmosphere"], location["ambient_sounds_night"]
    return location["description"], location["atmosphere"], location["ambient_sounds"]


def assert_snapshot(packet: dict, location: dict, period: str) -> None:
    assert not {"conditions", "open_sky"} & packet["location"].keys()
    assert packet["world_state"]["time"] == period
    assert tuple(
        packet["location"][field] for field in ("description", "atmosphere", "ambient_sounds")
    ) == presentation(location, period)


@pytest.mark.parametrize(("hour", "period"), [(21, "night"), (10, "morning")])
async def test_startup_uses_clock(livekit_server, reset_db_pool, tmp_path, set_aethos_clock, monkeypatch, hour, period):
    clock = ManualClock()
    monkeypatch.setattr(background_process, "LimitClock", lambda: clock)
    set_aethos_clock(hour)
    async with episode(
        livekit_server, tmp_path, prepare=prepare_persisted_player, initial_agent="ExplorationAgent"
    ) as run:
        location = await db_content_queries.get_location(MARKET)
        assert location is not None
        description, atmosphere, ambience = presentation(location, period)
        background = run.session.userdata.background
        assert background is not None
        await background.refresh_companion_context()
        scene = await run.command("enter_location", {"location_id": MARKET})
        assert scene["location"]["description"] == description
        assert scene["location"]["atmosphere"] == atmosphere
        query = await run.command("query_info", {"kind": "location", "target_id": MARKET})
        assert query["description"] == description
        assert query["atmosphere"] == atmosphere
        assert_snapshot(run.packets(E.SESSION_INIT)[-1], location, period)
        assert run.instructed(f"CURRENT SCENE — {location['name']} ({period})\n{description}\nAtmosphere: {atmosphere}")
        weather = COAST_RAIN if period == "night" else COAST_BREEZE
        assert scene["location"]["weather"] == query["weather"] == weather
        assert run.instructed(f"SCENE — {period} | ambient: {ambience} | weather: {weather} |")
        assert run.instructed(f"[Context: {location['name']}, {period}]")

        previous = len(run.packets(E.SESSION_INIT))
        next_hour, next_period = (10, "morning") if period == "night" else (21, "night")
        set_aethos_clock(next_hour)
        await run.reconnect()
        await until(lambda: len(run.packets(E.SESSION_INIT)) > previous)
        assert_snapshot(run.packets(E.SESSION_INIT)[-1], location, next_period)
        await advance_maintenance(clock)
        next_weather = COAST_BREEZE if period == "night" else COAST_RAIN
        await until(lambda: f"| weather: {next_weather} |" in text_instructions(run.session.current_agent))


async def test_night_arrival(livekit_server, reset_db_pool, tmp_path, set_aethos_clock):
    set_aethos_clock(21)
    async with episode(
        livekit_server, tmp_path, prepare=prepare_persisted_player, initial_agent="ExplorationAgent"
    ) as run:
        location = await db_content_queries.get_location(DOCK)
        assert location is not None
        description, atmosphere, ambience = presentation(location, "night")
        scene = await run.command("move_player", {"destination_id": DOCK})
        assert scene["location"]["description"] == description
        assert scene["location"]["atmosphere"] == atmosphere
        await until(lambda: run.packets(E.LOCATION_CHANGED))
        packet = run.packets(E.LOCATION_CHANGED)[-1]
        assert (packet["time_of_day"], packet["atmosphere"], packet["ambient_sounds"]) == (
            "night",
            atmosphere,
            ambience,
        )


async def test_first_greeting_leaves_time_to_the_scene(livekit_server, reset_db_pool, tmp_path, set_aethos_clock):
    async def prepare(player_id: str) -> None:
        await prepare_persisted_player(player_id, location="")

    set_aethos_clock(9)
    async with episode(livekit_server, tmp_path, prepare=prepare, initial_agent="ExplorationAgent") as run:
        invitation = "End with something that invites the player to look around or explore."
        await until(lambda: run.instructed(invitation))
        greeting = next(
            item.text_content
            for request in run.requests
            for item in request["chat_ctx"].items
            if invitation in (getattr(item, "text_content", None) or "")
        )
        assert f"Call enter_location with '{MARKET}'" in greeting
        assert not re.search(
            r"\b(dawn|morning|afternoon|dusk|night|evening|day|daytime|noon|midnight)\b|winding down|packing stalls",
            greeting,
            re.I,
        )
        location = await db_content_queries.get_location(MARKET)
        assert location is not None
        scene = await run.command("enter_location", {"location_id": MARKET})
        assert scene["location"]["description"] == location["description"]


@pytest.mark.parametrize("destination", [DOCK, "accord_forge"])
async def test_arrival_keeps_first_period_across_nightfall(reset_db_pool, monkeypatch, destination):
    walk = GnasherHarness()
    try:
        await walk.prepare(location=MARKET, tools=[wrap_tool(move_player)])
        location = await db_content_queries.get_location(destination)
        assert location is not None
        dusk = dial_instant(17, minute=59)
        night = dial_instant(18)
        instants = iter((dusk,))
        monkeypatch.setattr(aethos_clock, "now", lambda: next(instants, night))

        scene = await walk.command("move_player", {"destination_id": destination})
        assert scene["location"]["description"] == location["description"]
        assert scene["location"]["atmosphere"] == location["atmosphere"]
        if destination == DOCK:
            assert scene["location"]["weather"] == COAST_BREEZE
        if destination == "accord_forge":
            assert "mentor_brannock_forgemaster" in {npc["id"] for npc in scene["npcs"]}
        assert walk.sd.room is not None
        (packet,) = (event for event in published_payloads(walk.sd.room) if event["type"] == E.LOCATION_CHANGED)
        assert (packet["time_of_day"], packet["atmosphere"], packet["ambient_sounds"]) == (
            "dusk",
            location["atmosphere"],
            location["ambient_sounds"],
        )
    finally:
        await walk.close()


@pytest.mark.parametrize("scenario", ["ordinary", "first_pass", "paused", "combat", "retry", "stale", "guest"])
async def test_live_period_change(livekit_server, reset_db_pool, tmp_path, set_aethos_clock, monkeypatch, scenario):
    import json

    from acceptance.rider_reentry_walk import saved_rider
    from livekit.rtc.participant import PublishDataError

    import db_mutations
    import game_events
    from combat_agent import CombatAgent

    clock = ManualClock()
    monkeypatch.setattr(background_process, "LimitClock", lambda: clock)
    start = asyncio.Event()
    original_run = background_process.BackgroundProcess._run

    async def delay_first_pass(background):
        await start.wait()
        await original_run(background)

    if scenario == "first_pass":
        monkeypatch.setattr(background_process.BackgroundProcess, "_run", delay_first_pass)

    async def prepare(player_id):
        if scenario == "combat":
            await saved_rider(player_id)
            await db_mutations.set_player_flag(player_id, "first_episode", "complete")
        else:
            await prepare_persisted_player(player_id, location=MARKET)

    set_aethos_clock(dial_instant(17, minute=59))
    async with (
        CleanupStack() as cleanup,
        episode(livekit_server, tmp_path, prepare=prepare, initial_agent="ExplorationAgent") as run,
    ):
        sd = run.session.userdata
        await until(lambda: run.packets(E.SESSION_INIT))
        assert run.packets(E.SESSION_INIT)[-1]["world_state"]["time"] == "dusk"
        room = sd.room
        background = sd.background
        assert room is not None and background is not None
        event_type = "time_of_day_changed"

        market = await db_content_queries.get_location(MARKET)
        assert market is not None

        def assert_scene(period: str, danger: str, weather: str) -> None:
            description, atmosphere, ambience = presentation(market, period)
            prompt = text_instructions(run.session.current_agent)
            assert f"CURRENT SCENE — {market['name']} ({period})\n{description}\nAtmosphere: {atmosphere}" in prompt
            assert (
                f"SCENE — {period} | ambient: {ambience} | weather: {weather} | danger: {danger}" in prompt.splitlines()
            )

        if scenario == "ordinary":
            await until(lambda: "SCENE — dusk" in text_instructions(run.session.current_agent))
            assert_scene("dusk", "moderate", COAST_BREEZE)

        if scenario != "first_pass":
            await advance_maintenance(clock)
            assert not run.packets(event_type)
        guest_location = "accord_guild_hall"
        guest_packets = []
        if scenario == "guest":
            guest = f"{run.player_id}-guest"
            await cleanup.defer_async(_delete_saved_player, guest)
            await prepare_persisted_player(guest, location=guest_location)
            _, guest_packets = await run.connect_member(guest)
            await until(lambda: any(packet["type"] == E.SESSION_INIT for packet, _ in guest_packets))
            (snapshot,) = (packet for packet, _ in guest_packets if packet["type"] == E.SESSION_INIT)
            assert snapshot["location"]["id"] == guest_location
            assert snapshot["world_state"]["time"] == "dusk"
        if scenario == "paused":
            background.pause()
        if scenario == "combat":
            receipt = await run.turn("enter_mode", mode="combat", encounter_id="fragment_shade")
            assert not receipt.is_error, receipt.output
            await until(lambda: sd.in_combat and isinstance(run.session.current_agent, CombatAgent))
        stale_arrival = None
        if scenario == "stale":
            await run.command("move_player", {"destination_id": "accord_guild_hall"})
            await run.command("move_player", {"destination_id": MARKET})
            await until(lambda: len(run.packets(E.LOCATION_CHANGED)) == 2)
            stale_arrival = run.packets(E.LOCATION_CHANGED)[-1]
            assert stale_arrival["time_of_day"] == "dusk"

        set_aethos_clock(18)
        start.set()
        if scenario == "retry":
            get_location = db_content_queries.get_location
            maintenance_task = background._task

            async def fail_location(*args, **kwargs):
                if asyncio.current_task() is maintenance_task:
                    raise OSError("period location read failed")
                return await get_location(*args, **kwargs)

            with monkeypatch.context() as patch:
                patch.setattr(db_content_queries, "get_location", fail_location)
                await advance_maintenance(clock)
            assert not run.packets(event_type)

            publish = room.local_participant.publish_data

            async def fail_period(data, **kwargs):
                if json.loads(data)["type"] == event_type:
                    raise PublishDataError("period send failed")
                await publish(data, **kwargs)

            with monkeypatch.context() as patch:
                patch.setattr(room.local_participant, "publish_data", fail_period)
                await advance_maintenance(clock)
            assert not run.packets(event_type)

            async def disconnected(_room):
                raise RuntimeError("test room disconnected")

            with monkeypatch.context() as patch:
                patch.setattr(room, "isconnected", lambda: False)
                patch.setattr(game_events, "_wait_for_connection", disconnected)
                await advance_maintenance(clock)
            assert not run.packets(event_type)

        speech_count = len(run.speeches)
        await advance_maintenance(clock)
        async with asyncio.timeout(5):
            await until(lambda: run.packets(event_type))
        location = await db_content_queries.get_location(MARKET)
        assert location is not None
        expected = {
            "type": event_type,
            "location_id": MARKET,
            "time_of_day": "night",
            "atmosphere": location["conditions"]["time_night"]["atmosphere"],
            "ambient_sounds": "harbor_quiet",
        }
        if scenario == "guest":
            hall = await db_content_queries.get_location(guest_location)
            assert hall is not None
            guest_expected = {
                **expected,
                "location_id": guest_location,
                "atmosphere": hall["conditions"]["time_night"]["atmosphere"],
                "ambient_sounds": "guild_hall_bustle",
            }
            expected_packets = [expected, guest_expected]
            await until(
                lambda: len(run.packets(event_type)) >= len(expected_packets),
                lambda: f"Period packets: {run.packets(event_type)!r}",
            )
            await until(lambda: any(packet == guest_expected for packet, _ in guest_packets))
        else:
            expected_packets = [expected]
        assert run.packets(event_type) == expected_packets
        await advance_maintenance(clock)
        assert run.packets(event_type) == expected_packets
        if scenario == "ordinary":
            assert len(run.speeches) == speech_count
            assert_scene("night", "safe", COAST_RAIN)
            set_aethos_clock(dial_instant(29, minute=59, day=101))
            await advance_maintenance(clock)
            assert_scene("night", "safe", COAST_RAIN)
            assert run.packets(event_type) == expected_packets

            set_aethos_clock(dial_instant(6, day=102))
            await advance_maintenance(clock)
            await until(lambda: len(run.packets(event_type)) > len(expected_packets))
            assert_scene("dawn", "moderate", COAST_BREEZE)
            dawn = {
                **expected,
                "time_of_day": "dawn",
                "atmosphere": market["atmosphere"],
                "ambient_sounds": market["ambient_sounds"],
            }
            await advance_maintenance(clock)
            assert run.packets(event_type) == [*expected_packets, dawn]

        if stale_arrival is not None:
            for old_scene in (stale_arrival, run.packets(E.SESSION_INIT)[0]):
                kind = old_scene["type"]
                recipients = [run.player_id] if kind == E.SESSION_INIT else None
                count = len(run.packets(event_type))
                receipt_start = len(run.events)
                await game_events.publish_game_event(
                    room,
                    kind,
                    {key: value for key, value in old_scene.items() if key != "type"},
                    sd.event_bus,
                    destination_identities=recipients,
                )
                await advance_maintenance(clock)
                async with asyncio.timeout(5):
                    await until(lambda count=count: len(run.packets(event_type)) > count)
                assert run.packets(event_type)[count:] == [expected]
                scene_updates = [
                    packet["type"]
                    for packet, sender in run.events[receipt_start:]
                    if sender == "episode-agent" and packet["type"] in (kind, event_type)
                ]
                assert scene_updates == [kind, event_type]


@pytest.mark.parametrize("location", ["accord_hearthstone_tavern", "greyvale_ruins_entrance"])
async def test_sheltered_location_has_no_weather(livekit_server, reset_db_pool, tmp_path, location):
    async def prepare(player_id: str) -> None:
        await prepare_persisted_player(player_id, location=location)

    async with episode(livekit_server, tmp_path, prepare=prepare, initial_agent="ExplorationAgent") as run:
        scene = await run.command("enter_location", {"location_id": location})
        query = await run.command("query_info", {"kind": "location", "target_id": location})
        (warm,) = [
            line for line in text_instructions(run.session.current_agent).splitlines() if line.startswith("SCENE —")
        ]
        assert "weather" not in scene["location"]
        assert "weather" not in query
        assert " | weather:" not in warm


async def test_query_and_warm_keep_the_sample_before_nightfall(livekit_server, reset_db_pool, tmp_path, monkeypatch):
    dusk = dial_instant(17, minute=59)
    night = dial_instant(18)
    async with episode(
        livekit_server, tmp_path, prepare=prepare_persisted_player, initial_agent="ExplorationAgent"
    ) as run:
        background = run.session.userdata.background
        assert background is not None
        query = game_tools(run.session.userdata, query_info)
        test_task = asyncio.current_task()
        original_now = aethos_clock.now
        instants = iter((dusk,))

        def now() -> datetime:
            return next(instants, night) if asyncio.current_task() is test_task else original_now()

        with monkeypatch.context() as clock:
            clock.setattr(aethos_clock, "now", now)
            result = await query("query_info", kind="location", target_id=MARKET)
            assert result["weather"] == COAST_BREEZE

            instants = iter((dusk,))
            await background.refresh_companion_context()
        assert f" | weather: {COAST_BREEZE} |" in text_instructions(run.session.current_agent)
