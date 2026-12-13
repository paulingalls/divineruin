import json
from datetime import datetime
from pathlib import Path

import pytest

from aethos_clock import aethos_day, install_world_clock, world_clock

ROOT = Path(__file__).resolve().parents[3]
CASES = json.loads((ROOT / "packages/shared/fixtures/aethos-day-cases.json").read_text())
CASE_IDS = [case["id"] for case in CASES]
assert CASE_IDS and len(CASE_IDS) == len(set(CASE_IDS))


@pytest.fixture
def corpus_clock():
    previous = world_clock()
    install_world_clock({"epoch": "2026-01-01T00:00:00-05:00", "day_start_hour": 6})
    try:
        yield
    finally:
        install_world_clock({"epoch": previous.epoch.isoformat(), "day_start_hour": previous.day_start_hour})


@pytest.mark.usefixtures("corpus_clock")
@pytest.mark.parametrize("instant, expected", [(row["instant"], row["expected"]) for row in CASES], ids=CASE_IDS)
def test_aethos_day(instant: str, expected: int) -> None:
    assert aethos_day(datetime.fromisoformat(instant)) == expected
