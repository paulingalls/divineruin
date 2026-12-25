# proof-family: sessions
"""Region media is offered through the reliable room packets."""

import json
from collections.abc import Callable
from datetime import datetime
from functools import partial
from pathlib import Path
from uuid import uuid4

import pytest
from _prompt_render_fixtures import text_instructions
from acceptance._livekit_client import aclose_room
from acceptance._seed_snapshot import local_release as local_release
from acceptance.first_episode_harness import _delete_saved_player, episode, prepare_persisted_player, until

import db_content_queries
import db_mutations
import event_types as E
from attribute_increase_events import publish_snapshots
from exit_policy import GateFacts
from media_prefetch import order_media
from movement_tools import apply_arrival

pytestmark = pytest.mark.pack_acceptance

MILLHAVEN = [
    "rural_town_uneasy",
    "village_night",
    "millhaven",
    "dungeon_ancient_hum",
    "greyvale_ruins_entrance",
    "wind_ruins",
    "greyvale_ruins_exterior",
    "greyvale_south_road",
    "hollow_wrongness",
    "greyvale_wilderness_north",
    "hollow_incursion_site",
    "tavern_busy",
    "millhaven_inn",
    "yanna_farmhouse",
]


def packets(events: list, kind: str) -> list[dict]:
    return [packet for packet, sender in events if packet["type"] == kind and sender == "episode-agent"]


@pytest.mark.usefixtures("local_release")
async def test_millhaven_start_reconnect_and_border(
    livekit_server: dict[str, str],
    tmp_path: Path,
    reset_db_pool: str,
    set_aethos_clock: Callable[[int | datetime], None],
) -> None:
    set_aethos_clock(10)
    prepare = partial(prepare_persisted_player, location="millhaven")
    async with episode(livekit_server, tmp_path, prepare=prepare, initial_agent="ExplorationAgent") as run:
        await until(lambda: packets(run.events, E.SESSION_INIT))
        initial = run.packets(E.SESSION_INIT)[0]
        assert initial["media_prefetch"] == MILLHAVEN
        assert initial["location"]["ambient_sounds"] == "rural_town_uneasy"
        set_aethos_clock(21)
        before_reconnect = len(run.packets(E.SESSION_INIT))
        await run.reconnect()
        await until(
            lambda: any(
                packet["world_state"]["time"] == "night" for packet in run.packets(E.SESSION_INIT)[before_reconnect:]
            )
        )
        reconnected = run.packets(E.SESSION_INIT)[-1]
        assert reconnected["media_prefetch"] == MILLHAVEN
        assert reconnected["location"]["ambient_sounds"] == "village_night"

        receipt = await run.command("move_player", {"destination_id": "greyvale_south_road"})
        await until(lambda: packets(run.events, E.LOCATION_CHANGED))
        (arrival,) = packets(run.events, E.LOCATION_CHANGED)
        assert arrival["new_location"] == receipt["location"]["id"] == "greyvale_south_road"
        listing = arrival["media_prefetch"]
        assert listing[: len(MILLHAVEN)] == [
            "rural_town_uneasy",
            "village_night",
            "greyvale_south_road",
            "dungeon_ancient_hum",
            "greyvale_ruins_entrance",
            "wind_ruins",
            "greyvale_ruins_exterior",
            "hollow_wrongness",
            "greyvale_wilderness_north",
            "hollow_incursion_site",
            "millhaven",
            "tavern_busy",
            "millhaven_inn",
            "yanna_farmhouse",
        ]
        assert "accord_market_square" in listing[len(MILLHAVEN) :]
        assert "accord_training_hall" not in listing
        assert "forest_night" not in listing
        assert len(listing) == len(set(listing))
        assert "media_prefetch" not in json.dumps(receipt)
        background = run.session.userdata.background
        assert background is not None
        await background.refresh_companion_context()
        instructions = text_instructions(run.session.current_agent)
        assert "CURRENT SCENE — South Road" in instructions
        assert "media_prefetch" not in instructions
        assert "market_bustle" not in instructions


@pytest.mark.usefixtures("local_release")
async def test_guest_key_controls_delivered_media(
    livekit_server: dict[str, str], tmp_path: Path, reset_db_pool: str
) -> None:
    exterior = "greyvale_ruins_exterior"
    entrance = "greyvale_ruins_entrance"
    locked_media = {"dungeon_resonance_deep", "greyvale_ruins_inner"}
    prepare = partial(prepare_persisted_player, location=exterior)
    guest = f"episode-guest-{uuid4().hex}"
    await prepare(guest)
    try:
        async with episode(livekit_server, tmp_path, prepare=prepare, initial_agent="ExplorationAgent") as run:
            await until(lambda: packets(run.events, E.SESSION_INIT))
            assert locked_media.isdisjoint(packets(run.events, E.SESSION_INIT)[0]["media_prefetch"])
            fragment = "greyvale_veil_fragment"
            await db_mutations.add_inventory_item(run.player_id, fragment, 1, tainted=False)
            room, events = await run.connect_member(guest)
            await until(lambda: packets(events, E.SESSION_INIT))
            assert locked_media.issubset(packets(events, E.SESSION_INIT)[-1]["media_prefetch"])
            assert await db_mutations.remove_inventory_item(run.player_id, fragment)
            await db_mutations.add_inventory_item(guest, fragment, 1, tainted=False)
            await run.command("move_player", {"destination_id": entrance})
            await until(lambda: packets(events, E.LOCATION_CHANGED) and packets(run.events, E.LOCATION_CHANGED))
            (received,) = packets(events, E.LOCATION_CHANGED)
            (broadcast,) = packets(run.events, E.LOCATION_CHANGED)
            assert received == broadcast
            assert received["new_location"] == entrance
            assert locked_media.issubset(received["media_prefetch"])

            before = len(run.packets(E.SESSION_INIT))
            await run.reconnect()
            await until(lambda: len(run.packets(E.SESSION_INIT)) > before)
            assert locked_media.issubset(run.packets(E.SESSION_INIT)[-1]["media_prefetch"])

            before = len(run.packets(E.SESSION_INIT))
            await publish_snapshots(run.session.userdata, [run.player_id])
            await until(lambda: len(run.packets(E.SESSION_INIT)) > before)
            assert locked_media.issubset(run.packets(E.SESSION_INIT)[-1]["media_prefetch"])

            await aclose_room(room)
            await until(lambda: guest not in run.session.userdata.present_member_ids)
            assert run.session.userdata.party.contains(guest)
            await run.command("move_player", {"destination_id": exterior})
            await until(lambda: len(packets(run.events, E.LOCATION_CHANGED)) == 2)
            assert locked_media.isdisjoint(packets(run.events, E.LOCATION_CHANGED)[-1]["media_prefetch"])
            assert "still_meadow" not in packets(run.events, E.LOCATION_CHANGED)[-1]["media_prefetch"]
            await run.command("move_player", {"destination_id": "greyvale_wilderness_north"})
            await until(lambda: len(packets(run.events, E.LOCATION_CHANGED)) == 3)
            assert "still_meadow" in packets(run.events, E.LOCATION_CHANGED)[-1]["media_prefetch"]

            _, rejoin = await run.connect_member(guest)
            await until(lambda: packets(rejoin, E.SESSION_INIT))
            assert locked_media.issubset(packets(rejoin, E.SESSION_INIT)[-1]["media_prefetch"])

            inn = "millhaven_inn"
            await apply_arrival(run.session.userdata, inn, await db_content_queries.get_location(inn))
            before = len(run.packets(E.SESSION_INIT))
            await run.command("rest", {"rest_type": "short", "use_song_of_rest": False})
            await until(lambda: len(run.packets(E.SESSION_INIT)) > before)
            rested = run.packets(E.SESSION_INIT)[-1]["media_prefetch"]
            assert rested[:2] == ["tavern_busy", inn]
            assert locked_media.issubset(rested)
    finally:
        await _delete_saved_player(guest)


def place(region: str, sound: str, **exits: dict) -> dict:
    return {"region": region, "ambient_sounds": sound, "exits": exits}


def test_retired_place_cannot_offer_media_or_open_a_path() -> None:
    locations = {
        "start": place("near", "home", north={"destination": "retired"}),
        "retired": {**place("near", "ruined", north={"destination": "overlook"}), "retired": {}},
        "overlook": place("near", "wind"),
    }
    assert order_media("start", locations, {"retired", "overlook"}, GateFacts()) == ["home"]


def test_only_usable_borders_from_the_current_place_seed_adjacent_regions() -> None:
    locations = {
        "start": place(
            "near",
            "home",
            north={"destination": "border_north"},
            east={"destination": "border_east"},
            south={"destination": "locked", "requires": {"item": "key"}},
        ),
        "border_north": place("north", "forest", north={"destination": "far"}),
        "border_east": place("east", "ocean"),
        "locked": place("south", "cave"),
        "far": place("far", "wind"),
    }
    assert order_media("start", locations, set(), GateFacts()) == ["home", "ocean", "forest"]
