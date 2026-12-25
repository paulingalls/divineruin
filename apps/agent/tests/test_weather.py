"""Read authored weather in independent, explicitly selected pack processes."""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import get_args

import pytest
from pack_files import pack_file

import aethos_clock

pytestmark = pytest.mark.pack_acceptance
AGENT = Path(__file__).resolve().parents[1]


def read_catalog(name: str):
    return json.loads(pack_file(f"{name}.json").read_text())


def read_seasons(regions: list[dict], *, reverse_weights: bool) -> list[tuple[str, int, str, str, str]]:
    from weather import read_weather

    aethos_clock.install_world_clock(read_catalog("world_clock"))
    clock = aethos_clock.world_clock()
    output = []
    for region in regions:
        if "weather" not in region:
            continue
        if reverse_weights:
            for pattern in region["weather"]["seasons"].values():
                pattern["weights"] = dict(reversed(list(pattern["weights"].items())))
        for day in range(1, 1 + len(get_args(aethos_clock.Season)) * clock.season_length_days + 1):
            for period, hour in clock.period_starts:
                instant = aethos_clock.dial_instant(day, hour * 60)
                kind = read_weather(region, instant)
                assert kind is not None
                output.append((region["id"], day, period, kind["id"], kind["line"]))
    return output


def test_independent_processes_read_the_same_eligible_sky():
    def walk(seed: str) -> list:
        run = subprocess.run(
            [sys.executable, __file__, seed],
            env={
                **os.environ,
                "GAME_PACK_DIR": str(pack_file("").parent),
                "PYTHONHASHSEED": seed,
                "PYTHONPATH": str(AGENT),
            },
            text=True,
            capture_output=True,
        )
        assert run.returncode == 0, run.stderr
        return json.loads(run.stdout)

    regions = {region["id"]: region for region in read_catalog("regions")}
    assert regions["sunward_coast"]["weather"]
    locations = read_catalog("locations")
    assert next(row for row in locations if row["id"] == "accord_market_square")["open_sky"] is True
    assert all("weather" in regions[row["region"]] for row in locations if row.get("open_sky"))
    first = walk("1")
    assert first
    assert first == walk("2")

    clock = aethos_clock.world_clock()
    readings = {}
    for region_id, day, period, kind, line in first:
        region = regions[region_id]
        season = aethos_clock.season(aethos_clock.aethos_dawn(day))
        weights = region["weather"]["seasons"][season]["weights"]
        eligible = {key for key, weight in weights.items() if weight > 0}
        assert 2 <= len(eligible) <= 3
        assert kind in eligible
        assert line == next(row["line"] for row in region["weather"]["kinds"] if row["id"] == kind)
        readings[region_id, day, period] = line
    assert len(first) == sum("weather" in row for row in regions.values()) * (
        len(get_args(aethos_clock.Season)) * clock.season_length_days + 1
    ) * len(clock.period_starts)
    assert readings["sunward_coast", 2, "morning"] == "A salt breeze whistles past."
    assert readings["sunward_coast", 3, "morning"] == "Damp air smells of seaweed."


def test_sunward_autumn_holds_changes_and_resets_at_dawn():
    from weather import read_weather

    region = next(region for region in read_catalog("regions") if region["id"] == "sunward_coast")
    breeze = "A salt breeze whistles past."
    rain = "Rain patters, sharp with salt."
    for day, hour, expected in (
        (8, 5, "Damp air smells of seaweed."),
        (8, 6, breeze),
        (99, 6, breeze),
        (99, 8, breeze),
        (101, 17, breeze),
        (101, 18, rain),
        (102, 5, rain),
        (102, 6, breeze),
    ):
        reading = read_weather(region, aethos_clock.dial_instant(day, hour * 60))
        assert reading is not None
        assert reading["line"] == expected, (day, hour, reading)


if __name__ == "__main__":
    print(json.dumps(read_seasons(read_catalog("regions"), reverse_weights=sys.argv[1] == "2")))
