import json
from datetime import datetime, timedelta, tzinfo

import pytest
from pack_files import pack_file

from aethos_clock import aethos_day, parse_world_clock


class NoOffset(tzinfo):
    def utcoffset(self, dt: datetime | None) -> timedelta | None:
        return None


@pytest.mark.parametrize("zone", [None, NoOffset()])
def test_aethos_day_rejects_timezone_less_instants(zone: tzinfo | None) -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        aethos_day(datetime(2026, 1, 1, tzinfo=zone))


def test_world_clock_refuses_timezone_less_epoch() -> None:
    # A naive epoch would shift every dawn by the host's timezone without an error.
    row = json.loads(pack_file("world_clock.json").read_text())
    with pytest.raises(ValueError, match="expected timezone"):
        parse_world_clock({**row, "epoch": "2026-01-01T00:00:00"})
