import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path
from re import escape

import pytest
from pack_files import ROOT, pack_file, scratch_pack

from aethos_clock import GameTime, aethos_instant, world_clock
from npc_schedule import location_for_schedule
from npcs import parse_npc_row
from world_schema import ContentSchemaError

pytestmark = pytest.mark.pack_acceptance


@pytest.fixture
def npc_rows() -> dict[str, dict]:
    return {row["id"]: row for row in json.loads(pack_file("npcs.json").read_text())}


def at(hour: int, minute: int, *, day: int = 2) -> datetime:
    since_dawn = ((hour - world_clock().day_start_hour) * 60 + minute) % (24 * 60)
    return aethos_instant(GameTime(day, Fraction(since_dawn * 60_000)))


def test_torin_changes_location_at_adjacent_schedule_boundaries(npc_rows: dict[str, dict]) -> None:
    schedule = npc_rows["guildmaster_torin"]["schedule"]
    assert schedule == {"07:00-22:00": "accord_guild_hall", "22:00-07:00": "torin_quarters"}
    assert location_for_schedule(schedule, at(21, 59)) == "accord_guild_hall"
    assert location_for_schedule(schedule, at(22, 0)) == "torin_quarters"
    assert location_for_schedule(schedule, at(0, 0)) == "torin_quarters"
    assert location_for_schedule(schedule, at(2, 0, day=3).astimezone(timezone(timedelta(hours=9)))) == "torin_quarters"
    assert location_for_schedule(schedule, at(6, 59)) == "torin_quarters"
    assert location_for_schedule(schedule, at(7, 0)) == "accord_guild_hall"


def test_lookup_reports_a_gap_between_slots() -> None:
    schedule = {"08:00-10:00": "hall", "11:00-12:00": "market"}
    assert location_for_schedule(schedule, at(9, 59)) == "hall"
    assert location_for_schedule(schedule, at(10, 0)) is None
    assert location_for_schedule(schedule, at(11, 0)) == "market"
    assert location_for_schedule({}, at(11, 0)) is None


def test_equal_endpoints_cover_the_full_day() -> None:
    schedule = {"08:00-08:00": "hall"}
    for hour, minute in [(23, 59), (0, 0), (7, 59), (8, 0)]:
        assert location_for_schedule(schedule, at(hour, minute)) == "hall"


@pytest.mark.parametrize(
    "npc_id, location",
    [
        ("wounded_rider", "accord_market_square"),
        ("syrath_operative_nyx", "accord_hearthstone_tavern"),
    ],
)
def test_shipped_full_day_schedules_include_the_last_minute(
    npc_rows: dict[str, dict], npc_id: str, location: str
) -> None:
    schedule = npc_rows[npc_id]["schedule"]
    assert location_for_schedule(schedule, at(23, 59)) == location
    assert location_for_schedule(schedule, at(0, 0)) == location
    assert schedule == {"00:00-24:00": location}


@pytest.mark.parametrize(
    "daytime, overnight, diagnostic",
    [
        ("07:60-22:00", "22:00-07:00", "'07:60-22:00': invalid start minute"),
        ("07:00-22:00", "22:00-08:00", "'07:00-22:00' overlaps '22:00-08:00'"),
    ],
)
def test_checker_refuses_invalid_torin_schedule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, daytime: str, overnight: str, diagnostic: str
) -> None:
    path = scratch_pack(tmp_path, monkeypatch) / "npcs.json"
    rows = json.loads(path.read_text())
    torin = next(row for row in rows if row["id"] == "guildmaster_torin")
    torin["schedule"] = {daytime: "accord_guild_hall", overnight: "torin_quarters"}
    path.write_text(json.dumps(rows))

    result = subprocess.run(
        [sys.executable, "scripts/content_check.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1, result.stdout + result.stderr
    assert f"npcs.json: guildmaster_torin: /schedule: {diagnostic}" in result.stdout


@pytest.mark.parametrize(
    "slot, diagnostic",
    [
        ("24:00-02:00", "invalid start hour"),
        ("22:00-24:01", "24:00 is the latest end"),
        ("07:00-21:60", "invalid end minute"),
    ],
)
def test_npc_admission_refuses_invalid_endpoints(npc_rows: dict[str, dict], slot: str, diagnostic: str) -> None:
    torin = npc_rows["guildmaster_torin"]
    with pytest.raises(
        ContentSchemaError, match=escape(f"npcs.json: guildmaster_torin: /schedule: {slot!r}: {diagnostic}")
    ):
        parse_npc_row(
            "guildmaster_torin",
            {**torin, "schedule": {slot: "accord_guild_hall"}},
            day_start_hour=world_clock().day_start_hour,
        )
