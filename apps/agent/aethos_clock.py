"""The seeded Aethos calendar and its deterministic dawn boundaries."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

_DAY = timedelta(days=1)


@dataclass(frozen=True)
class WorldClock:
    epoch: datetime
    day_start_hour: int

    @property
    def first_dawn(self) -> datetime:
        return self.epoch.astimezone(UTC) + timedelta(hours=self.day_start_hour)


_clock: WorldClock | None = None


CATALOG_TABLE = "world_clock"


def parse_world_clock(row: object) -> WorldClock:
    if not isinstance(row, dict) or not isinstance(row.get("epoch"), str):
        raise ValueError("world_clock.epoch: expected ISO datetime")
    epoch = datetime.fromisoformat(row["epoch"])
    if epoch.utcoffset() is None:
        raise ValueError("world_clock.epoch: expected timezone")
    hour = row.get("day_start_hour")
    if type(hour) is not int or not 0 <= hour <= 23:
        raise ValueError("world_clock.day_start_hour: expected integer from 0 through 23")
    return WorldClock(epoch, hour)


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


def aethos_day(instant: datetime) -> int:
    """Return the civil day number of the most recent Aethos dawn."""
    if instant.utcoffset() is None:
        raise ValueError("Aethos day requires a timezone-aware datetime")
    return 1 + (instant.astimezone(UTC) - world_clock().first_dawn) // _DAY


def aethos_dawn(day: int) -> datetime:
    return world_clock().first_dawn + (day - 1) * _DAY
