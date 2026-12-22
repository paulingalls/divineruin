from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import patch

import aethos_clock

_SEASON_START = {"spring": 1, "summer": 8, "autumn": 15, "winter": 22}


@contextmanager
def season_clock(season: str) -> Iterator[None]:
    with patch.object(aethos_clock, "now", return_value=aethos_clock.aethos_dawn(_SEASON_START[season])):
        yield
