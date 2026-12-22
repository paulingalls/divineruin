from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from fractions import Fraction
from unittest.mock import patch

import aethos_clock

_SEASON_START = {"spring": 1, "summer": 8, "autumn": 15, "winter": 22}


def dial_instant(hour: int, *, day: int = 101, minute: int = 0) -> datetime:
    clock = aethos_clock.world_clock()
    return aethos_clock.aethos_instant(
        aethos_clock.GameTime(day, Fraction(((hour - clock.day_start_hour) * 60 + minute) * 60_000))
    )


@contextmanager
def fixed_clock(hour: int = 10) -> Iterator[None]:
    with patch.object(aethos_clock, "now", return_value=dial_instant(hour)):
        yield


@contextmanager
def season_clock(season: str) -> Iterator[None]:
    with patch.object(aethos_clock, "now", return_value=aethos_clock.aethos_dawn(_SEASON_START[season])):
        yield
