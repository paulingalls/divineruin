from datetime import datetime, timedelta, tzinfo

import pytest
from test_aethos_clock import corpus_clock as corpus_clock

from aethos_clock import aethos_day, parse_world_clock


class NoOffset(tzinfo):
    def utcoffset(self, dt: datetime | None) -> timedelta | None:
        return None


@pytest.mark.parametrize("zone", [None, NoOffset()])
def test_aethos_day_rejects_timezone_less_instants(zone: tzinfo | None) -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        aethos_day(datetime(2026, 1, 1, tzinfo=zone))


@pytest.mark.usefixtures("corpus_clock")
def test_aethos_day_accepts_an_aware_instant_with_an_offset() -> None:
    assert aethos_day(datetime.fromisoformat("2026-01-01T06:00:00-05:00")) == 1


def test_world_clock_refuses_timezone_less_epoch() -> None:
    # A naive epoch would shift every dawn by the host's timezone without an error.
    with pytest.raises(ValueError, match="expected timezone"):
        parse_world_clock({"epoch": "2026-01-01T00:00:00", "day_start_hour": 6})
