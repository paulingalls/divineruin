from datetime import datetime, timedelta, tzinfo

import pytest

from aethos_clock import aethos_day, parse_world_clock


class NoOffset(tzinfo):
    def utcoffset(self, dt: datetime | None) -> timedelta | None:
        return None


@pytest.mark.parametrize("zone", [None, NoOffset()])
def test_aethos_day_rejects_timezone_less_instants(zone: tzinfo | None) -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        aethos_day(datetime(2026, 1, 1, tzinfo=zone))


def test_aethos_day_accepts_an_aware_instant_with_an_offset() -> None:
    assert aethos_day(datetime.fromisoformat("2026-01-01T06:00:00-05:00")) == 1


# Either row, if admitted, shifts every dawn without an error: a naive epoch by the host's
# zone, a negative hour by that many hours before midnight.
@pytest.mark.parametrize(
    ("row", "message"),
    [
        ({"epoch": "2026-01-01T00:00:00", "day_start_hour": 6}, "expected timezone"),
        ({"epoch": "2026-01-01T00:00:00-05:00", "day_start_hour": -1}, "0 through 23"),
    ],
)
def test_world_clock_refuses_rows_that_shift_dawn_silently(row: dict, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_world_clock(row)
