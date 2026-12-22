import re

import pytest
from acceptance.first_episode_harness import episode, prepare_persisted_player, until
from acceptance.mawling_harness import MawlingHarness
from aethos_clock_fixture import dial_instant
from sample_fixtures import published_payloads

import aethos_clock
import db_content_queries
import event_types as E
from fate_tool_boundary import wrap_tool
from movement_tools import move_player

pytestmark = [pytest.mark.pack_acceptance, pytest.mark.asyncio]

MARKET = "accord_market_square"
DOCK = "accord_dockside"


def presentation(location: dict, period: str) -> tuple[str, str, str]:
    if period == "night":
        night = location["conditions"]["time_night"]
        return night["description_override"], night["atmosphere"], location["ambient_sounds_night"]
    return location["description"], location["atmosphere"], location["ambient_sounds"]


def assert_snapshot(packet: dict, location: dict, period: str) -> None:
    assert packet["world_state"]["time"] == period
    assert tuple(
        packet["location"][field] for field in ("description", "atmosphere", "ambient_sounds")
    ) == presentation(location, period)


@pytest.mark.parametrize(("hour", "period"), [(21, "night"), (10, "morning")])
async def test_startup_uses_clock(livekit_server, reset_db_pool, tmp_path, set_aethos_clock, hour, period):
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
        assert run.instructed(f"SCENE — {period} | ambient: {ambience} |")
        assert run.instructed(f"[Context: {location['name']}, {period}]")

        previous = len(run.packets(E.SESSION_INIT))
        next_hour, next_period = (10, "morning") if period == "night" else (21, "night")
        set_aethos_clock(next_hour)
        await run.reconnect()
        await until(lambda: len(run.packets(E.SESSION_INIT)) > previous)
        assert_snapshot(run.packets(E.SESSION_INIT)[-1], location, next_period)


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


async def test_arrival_keeps_first_period_across_nightfall(reset_db_pool, monkeypatch):
    walk = MawlingHarness()
    try:
        await walk.prepare(location=MARKET, tools=[wrap_tool(move_player)])
        location = await db_content_queries.get_location(DOCK)
        assert location is not None
        dusk = dial_instant(17, minute=59)
        night = dial_instant(18)
        instants = iter((dusk,))
        monkeypatch.setattr(aethos_clock, "now", lambda: next(instants, night))

        scene = await walk.command("move_player", {"destination_id": DOCK})
        assert scene["location"]["description"] == location["description"]
        assert scene["location"]["atmosphere"] == location["atmosphere"]
        assert walk.sd.room is not None
        (packet,) = (event for event in published_payloads(walk.sd.room) if event["type"] == E.LOCATION_CHANGED)
        assert (packet["time_of_day"], packet["atmosphere"], packet["ambient_sounds"]) == (
            "dusk",
            location["atmosphere"],
            location["ambient_sounds"],
        )
    finally:
        await walk.close()
