import json
import time
from datetime import UTC, datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

import aethos_clock as clock

ROOT = Path(__file__).resolve().parents[3]
CASES = json.loads((ROOT / "packages/shared/fixtures/aethos-day-cases.json").read_text())
CASE_IDS = [case["id"] for case in CASES]
assert CASE_IDS and len(CASE_IDS) == len(set(CASE_IDS))


@pytest.fixture
def corpus_clock(monkeypatch):
    row = json.loads((ROOT / "games/divineruin/content/world_clock.json").read_text())
    monkeypatch.setattr(clock, "_clock", clock.parse_world_clock(row))


@pytest.mark.usefixtures("corpus_clock")
@pytest.mark.parametrize("instant, expected", [(row["instant"], row["expected"]) for row in CASES], ids=CASE_IDS)
def test_aethos_day(instant: str, expected: int) -> None:
    assert clock.aethos_day(datetime.fromisoformat(instant)) == expected


@pytest.mark.parametrize("length", [48, 7])
def test_game_time_exact_coordinate_and_inverse(monkeypatch, length: int) -> None:
    row = json.loads((ROOT / "games/fixture/content/world_clock.json").read_text())
    row["day_length_hours"] = length
    monkeypatch.setattr(clock, "_clock", clock.parse_world_clock(row))
    first_dawn = datetime.fromisoformat(row["epoch"]) + timedelta(seconds=length * 750)
    for real_ms in (-length * 3_600_000 - 1, -1, 0, 1, 999, length * 3_600_000):
        instant = (first_dawn + timedelta(milliseconds=real_ms)).astimezone(timezone(timedelta(hours=-5)))
        day, remainder = divmod(real_ms, length * 3_600_000)
        expected = clock.GameTime(day + 1, Fraction(remainder * 24, length))
        assert clock.game_time(instant) == expected
        assert clock.aethos_instant(expected) == instant
    for instant in (datetime.min.replace(tzinfo=UTC), datetime.max.replace(tzinfo=UTC, microsecond=999000)):
        assert clock.aethos_instant(clock.game_time(instant)) == instant
    assert clock.aethos_dawn(2) - clock.aethos_dawn(1) == timedelta(hours=length)


@pytest.mark.parametrize(
    "hour, before, after",
    [
        (5, "night", "dawn"),
        (8, "dawn", "morning"),
        (12, "morning", "afternoon"),
        (16, "afternoon", "dusk"),
        (18, "dusk", "night"),
        (24, "night", "night"),
    ],
)
def test_period_start_is_inclusive(hour: int, before: str, after: str) -> None:
    instant = datetime(2026, 3, 3, tzinfo=UTC) + timedelta(hours=2 * hour)
    assert clock.period(instant - timedelta(milliseconds=1)) == before
    assert clock.period(instant) == after
    assert clock.period(instant + timedelta(milliseconds=1)) == after


def test_spoken_time_turns_at_midnight_and_reads_the_aethos_dial() -> None:
    opening = datetime(2026, 3, 9, 12, tzinfo=UTC)
    midnight = opening - timedelta(hours=12)
    assert clock.spoken_time(opening, midnight) == "today at 06:00"
    assert clock.spoken_time(opening, midnight - timedelta(milliseconds=1)) == "tomorrow at 06:00"
    assert clock.spoken_time(opening, midnight - timedelta(hours=49)) == "in 2 days at 06:00"
    assert clock.spoken_time(midnight, midnight - timedelta(hours=1)) == "tomorrow at 00:00"


@pytest.mark.parametrize("start_date", [(3, 6), (10, 30)])
def test_boundary_crossings_through_dst(monkeypatch, start_date: tuple[int, int]) -> None:
    zone = ZoneInfo("America/New_York")
    start = datetime(2026, *start_date, tzinfo=UTC)
    crossings: dict[str, list[datetime]] = {name: [] for name in ("dawn", "morning", "afternoon", "dusk", "night")}
    step = timedelta(minutes=10)
    with monkeypatch.context() as env:
        env.setenv("TZ", zone.key)
        time.tzset()
        try:
            for tick in range(1, 577):
                current = start + tick * step
                for name, seen in crossings.items():
                    if clock.crossed_boundary((current - step).astimezone(zone), current.astimezone(zone), name):
                        seen.append(current)
        finally:
            env.undo()
            time.tzset()
    for name, seen in crossings.items():
        first, second = seen
        assert second - first == timedelta(hours=48)
        assert clock.period(first - timedelta(milliseconds=1)) != name
        assert clock.period(first) == name


def test_boundary_crossing_uses_open_left_closed_right_and_counts_skipped_cycles() -> None:
    boundary = clock.aethos_dawn(-1)
    before = boundary - timedelta(milliseconds=1)
    assert clock.crossed_boundary(before, boundary, "dawn")
    assert not clock.crossed_boundary(boundary, boundary, "dawn")
    assert not clock.crossed_boundary(boundary, boundary + timedelta(milliseconds=1), "dawn")
    assert clock.period(before) == clock.period(before + timedelta(hours=96))
    assert clock.crossed_boundary(before, before + timedelta(hours=96), "dawn")


@pytest.mark.parametrize(
    "day, before, after",
    [
        (1, "winter", "spring"),
        (7, "spring", "spring"),
        (8, "spring", "summer"),
        (15, "summer", "autumn"),
        (22, "autumn", "winter"),
        (28, "winter", "winter"),
        (29, "winter", "spring"),
    ],
)
def test_season_at_dawn(day: int, before: str, after: str) -> None:
    dawn = clock.aethos_dawn(day)
    tick = timedelta(microseconds=1)
    assert clock.season(dawn - tick) == before
    assert clock.season(dawn) == after
    assert clock.season(dawn + tick) == after


def test_season_stays_spring_across_aethos_midnight() -> None:
    hour = Fraction(3_600_000)
    midnight = clock.aethos_instant(clock.GameTime(7, (24 - clock.world_clock().day_start_hour) * hour))
    assert clock.season(midnight - timedelta(microseconds=1)) == "spring"
    assert clock.season(midnight) == "spring"


def test_season_uses_authored_length(monkeypatch) -> None:
    row = json.loads((ROOT / "games/fixture/content/world_clock.json").read_text())
    row["season_length_days"] = 2
    monkeypatch.setattr(clock, "_clock", clock.parse_world_clock(row))
    assert clock.season(clock.aethos_dawn(3)) == "summer"
