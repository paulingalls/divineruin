from datetime import UTC, datetime, timedelta
from fractions import Fraction

import pytest

from aethos_clock import aethos_dawn, aethos_day, game_time, period

pytestmark = pytest.mark.pack_acceptance


def test_shipped_dial_and_night_swap_every_real_day() -> None:
    dawn = aethos_dawn(1)
    assert dawn == datetime(2026, 1, 1, 17, tzinfo=UTC)
    assert aethos_day(dawn + timedelta(hours=48)) == 2
    assert game_time(dawn + timedelta(hours=24)).milliseconds_since_dawn == Fraction(43_200_000)
    for hour in range(24):
        first = dawn + timedelta(hours=hour)
        second = first + timedelta(hours=24)
        assert (period(first) == "night") != (period(second) == "night")
