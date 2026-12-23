from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import get_args
from unittest.mock import patch

import aethos_clock


def dial_instant(hour: int, *, day: int = 101, minute: int = 0) -> datetime:
    return aethos_clock.dial_instant(day, hour * 60 + minute)


def schedule_instant(hour: int, minute: int = 0, *, day: int = 2) -> datetime:
    if hour < aethos_clock.world_clock().day_start_hour:
        hour += 24
    return dial_instant(hour, minute=minute, day=day)


@contextmanager
def fixed_clock(hour: int = 10) -> Iterator[None]:
    with patch.object(aethos_clock, "now", return_value=dial_instant(hour)):
        yield


@contextmanager
def season_clock(season: str) -> Iterator[None]:
    index = get_args(aethos_clock.Season).index(season)
    day = 1 + index * aethos_clock.world_clock().season_length_days
    with patch.object(aethos_clock, "now", return_value=aethos_clock.aethos_dawn(day)):
        yield
