"""The seeded Aethos calendar and its deterministic dawn boundaries."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from typing import Literal, cast

from world_schema import ContentSchemaError, schema_enum, validate_world_row

_HOUR_MS = 3_600_000
_DIAL_MS = 24 * _HOUR_MS
_MICROSECOND = timedelta(microseconds=1)
_DAY_START_PERIOD, *_LATER_PERIODS = schema_enum("wire/events/world.schema.json", "$defs", "aethosPeriod")

Season = Literal["spring", "summer", "autumn", "winter"]
_SEASONS: tuple[Season, ...] = ("spring", "summer", "autumn", "winter")


@dataclass(frozen=True)
class WorldClock:
    epoch: datetime
    day_start_hour: int

    day_length_hours: int
    season_length_days: int
    periods: tuple[tuple[str, int], ...]

    @property
    def real_day(self) -> timedelta:
        return timedelta(hours=self.day_length_hours)

    @property
    def period_starts(self) -> tuple[tuple[str, int], ...]:
        return ((_DAY_START_PERIOD, self.day_start_hour), *self.periods)

    def elapsed(self, game_ms: Fraction) -> timedelta:
        real_us = game_ms * (self.real_day // _MICROSECOND) / _DIAL_MS
        if real_us.denominator != 1:
            raise ValueError("Game time is not representable at datetime precision")
        return timedelta(microseconds=real_us.numerator)

    @property
    def first_dawn(self) -> datetime:
        return self.epoch.astimezone(UTC) + self.elapsed(Fraction(self.day_start_hour * _HOUR_MS))


@dataclass(frozen=True)
class GameTime:
    day: int
    milliseconds_since_dawn: Fraction


_clock: WorldClock | None = None


CATALOG_TABLE = "world_clock"


def parse_world_clock(row: object) -> WorldClock:
    validate_world_row("world_clock", "world_clock.json", "world_clock", row)
    data = cast(dict, row)
    epoch = datetime.fromisoformat(data["epoch"])
    if epoch.utcoffset() is None:
        raise ValueError("world_clock.epoch: expected timezone")
    dawn = int(data["day_start_hour"])
    hours = data["periods"]
    if _DAY_START_PERIOD in hours:
        raise ContentSchemaError(f"world_clock.json: world_clock: /periods/{_DAY_START_PERIOD}: use day_start_hour")
    for name in _LATER_PERIODS:
        if name not in hours:
            raise ContentSchemaError(f"world_clock.json: world_clock: /periods/{name}: required property is missing")
    starts = tuple((name, int(hours[name])) for name in _LATER_PERIODS)
    previous = dawn
    for name, hour in starts:
        if hour <= previous:
            raise ContentSchemaError(
                f"world_clock.json: world_clock: /periods/{name}: must start after hour {previous}"
            )
        previous = hour
    return WorldClock(epoch, dawn, int(data["day_length_hours"]), int(data["season_length_days"]), starts)


def install_world_clock(row: object) -> None:
    global _clock
    _clock = parse_world_clock(row)


async def load_world_clock() -> None:
    from db import fetch_catalog

    install_world_clock((await fetch_catalog("SELECT id, data FROM world_clock"))["world_clock"])


def is_loaded() -> bool:
    return _clock is not None


def world_clock() -> WorldClock:
    if _clock is None:
        raise RuntimeError("world_clock catalog is not loaded")
    return _clock


def now() -> datetime:
    return datetime.now(UTC)


def _utc(instant: datetime) -> datetime:
    if instant.utcoffset() is None:
        raise ValueError("Aethos clock requires a timezone-aware datetime")
    return instant.astimezone(UTC)


def game_time(instant: datetime) -> GameTime:
    utc = _utc(instant)
    clock = world_clock()
    day, elapsed = divmod(utc - clock.first_dawn, clock.real_day)
    offset = Fraction((elapsed // _MICROSECOND) * _DIAL_MS, clock.real_day // _MICROSECOND)
    return GameTime(day + 1, offset)


def aethos_instant(game: GameTime) -> datetime:
    clock = world_clock()
    offset = (game.day - 1) * _DIAL_MS + clock.day_start_hour * _HOUR_MS + game.milliseconds_since_dawn
    return clock.epoch.astimezone(UTC) + clock.elapsed(offset)


def dial_instant(day: int, minute: int) -> datetime:
    """Convert dial minutes to an instant relative to the civil day's dawn."""
    dawn_minute = world_clock().day_start_hour * 60
    offset = Fraction((minute - dawn_minute) * 60_000)
    return aethos_instant(GameTime(day, offset))


def aethos_day(instant: datetime) -> int:
    """Return the civil day number of the most recent Aethos dawn."""
    return game_time(instant).day


def _season_position(day: int) -> tuple[int, int]:
    return divmod(day - 1, world_clock().season_length_days)


def season(instant: datetime) -> Season:
    index, _ = _season_position(aethos_day(instant))
    return _SEASONS[index % len(_SEASONS)]


def season_first_day(instant: datetime) -> int:
    day = aethos_day(instant)
    _, days_into_season = _season_position(day)
    return day - days_into_season


def aethos_dawn(day: int) -> datetime:
    clock = world_clock()
    return clock.first_dawn + (day - 1) * clock.real_day


def _midnight_dial(instant: datetime) -> tuple[int, int]:
    game = game_time(instant)
    since_midnight = world_clock().day_start_hour * _HOUR_MS + game.milliseconds_since_dawn
    day, ms = divmod(game.day * _DIAL_MS + since_midnight, _DIAL_MS)
    return int(day), int(ms // 60_000)


def minute_of_day(instant: datetime) -> int:
    """Return the minute on the midnight-based Aethos dial."""
    return _midnight_dial(instant)[1]


def spoken_time(instant: datetime, as_of: datetime) -> str:
    """Name an instant the way a character would, on the Aethos dial and relative to now.

    Listeners change "today" at midnight, not at the dawn that turns the stored day number.
    """
    day, minute = _midnight_dial(instant)
    days = day - _midnight_dial(as_of)[0]
    when = {0: "today", 1: "tomorrow"}.get(days, f"in {days} days")
    return f"{when} at {minute // 60:02}:{minute % 60:02}"


def period(instant: datetime) -> str:
    clock = world_clock()
    offset = game_time(instant).milliseconds_since_dawn
    return next(
        name for name, hour in reversed(clock.period_starts) if offset >= (hour - clock.day_start_hour) * _HOUR_MS
    )


def crossed_boundary(prev: datetime, now: datetime, boundary: str) -> bool:
    start, end = _utc(prev), _utc(now)
    if end < start:
        raise ValueError("Aethos boundary interval ends before it starts")
    clock = world_clock()
    starts = dict(clock.period_starts)
    if boundary not in starts:
        raise ValueError(f"Unknown Aethos boundary {boundary!r}")
    first = clock.epoch.astimezone(UTC) + clock.elapsed(Fraction(starts[boundary] * _HOUR_MS))
    return (end - first) // clock.real_day > (start - first) // clock.real_day
