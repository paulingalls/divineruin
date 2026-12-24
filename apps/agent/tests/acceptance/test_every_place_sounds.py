"""Check the shipped location beds at arrival and on the delivered audio bytes."""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from acceptance.mawling_harness import MawlingHarness
from aethos_clock_fixture import fixed_clock
from pack_files import ROOT, pack_file
from sample_fixtures import published_payloads
from wire_room_packets import reliable_game_packets

import db_content_queries
import event_types as E
from aethos_clock import world_clock
from fate_tool_boundary import wrap_tool
from movement_tools import apply_arrival, move_player
from time_of_day_events import TimeOfDayEvents

pytestmark = pytest.mark.pack_acceptance


def audio_manifest() -> dict[str, dict[str, Any]]:
    return {row["id"]: row for row in json.loads(pack_file("audio_manifest.json").read_text())}


@pytest.mark.asyncio
async def test_every_arrival_names_its_authored_bed(reset_db_pool: str) -> None:
    authored = {row["id"]: row for row in json.loads(pack_file("locations.json").read_text())}
    seeded = await db_content_queries.get_all_locations()
    assert authored and seeded.keys() == authored.keys()
    sounds = audio_manifest()
    failures = []
    walk = MawlingHarness()
    try:
        await walk.prepare(companion=None)
        assert walk.sd.room is not None
        for destination, row in authored.items():
            for period, hour in world_clock().period_starts:
                before = len(published_payloads(walk.sd.room))
                with fixed_clock(hour):
                    await apply_arrival(walk.sd, destination, seeded[destination])
                (packet,) = [
                    event for event in published_payloads(walk.sd.room)[before:] if event["type"] == E.LOCATION_CHANGED
                ]
                field = "ambient_sounds_night" if period == "night" else "ambient_sounds"
                sound = row.get(field)
                assert (packet["new_location"], packet["time_of_day"]) == (destination, period)
                entry = sounds.get(sound or "", {})
                asset = entry.get("asset")
                if (
                    not sound
                    or packet["ambient_sounds"] != sound
                    or entry.get("kind") != "soundscape"
                    or not asset
                    or not (ROOT / asset).is_file()
                ):
                    failures.append(f"{destination} at {period}: {field}={sound!r}, event={packet['ambient_sounds']!r}")
    finally:
        await walk.close()
    assert not failures, "\n".join(failures)


async def capture_place_sound_packets() -> dict[str, Any]:
    walk = MawlingHarness()
    try:
        with fixed_clock():
            await walk.prepare(companion=None, location="accord_market_square", tools=[wrap_tool(move_player)])
            for destination in ("accord_forge", "accord_market_square", "greyvale_south_road", "millhaven"):
                arrival = await walk.command("move_player", {"destination_id": destination})
                assert arrival["location"]["id"] == destination
            clock = TimeOfDayEvents(walk.sd)
            await clock.maybe_publish([])
        with fixed_clock(dict(world_clock().period_starts)["night"]):
            await clock.maybe_publish([])
        assert walk.sd.room is not None
        packets = reliable_game_packets(walk.sd.room, walk.sd.primary_player_id)
        return {"playerId": walk.sd.primary_player_id, "packets": packets}
    finally:
        await walk.close()


@pytest.mark.parametrize(
    ("identity", "source_take"),
    [
        ("forge_hammering", "blacksmith_shop_interior_v1_ENV-014.mp3"),
        ("training_hall_practice", None),
        ("town_night", "town_night_v1_ENV-002.mp3"),
        ("village_night", "millhaven_village_night_v1_ENV-005.mp3"),
        ("forest_night", "forest_road_night_normal_v1_ENV-008.mp3"),
    ],
)
def test_delivered_loop(identity: str, source_take: str | None) -> None:
    row = audio_manifest()[identity]
    path = ROOT / row["asset"]
    assert path.is_file()
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=codec_name,sample_rate,bit_rate:format=duration",
            "-of",
            "json",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    info = json.loads(probe.stdout)
    (stream,) = info["streams"]
    assert stream["codec_name"] == "mp3"
    assert int(stream["sample_rate"]) == 44100
    assert 0 < int(stream["bit_rate"]) <= 160000
    assert float(info["format"]["duration"]) == pytest.approx(row["generation"]["duration"], abs=0.15)
    measured = measure_loudness(path)
    assert -27 <= float(measured["input_i"]) <= -25, measured
    assert float(measured["input_tp"]) <= -3, measured

    provenance = row["provenance"]
    assert provenance["levelling"]["method"] == "ffmpeg volume"
    assert isinstance(provenance["levelling"]["gain_db"], (int, float))
    recipe = row["generation"]
    assert recipe["prompt"].strip()
    if source_take is None:
        assert recipe["recorded"] and recipe["engine"] == "stable-audio-3-medium"
        assert isinstance(recipe["seed"], int)
        assert provenance["levelling"]["limiter"].startswith("alimiter=")
    else:
        assert provenance["source"]["engine"] == "stable-audio-open-1.0"
        assert provenance["source"]["take"] == source_take
        assert not recipe["recorded"]


def measure_loudness(path: Path) -> dict[str, str]:
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(path), "-af", "loudnorm=print_format=json", "-f", "null", "-"],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    return json.loads(result.stderr[result.stderr.rindex("{") : result.stderr.rindex("}") + 1])
