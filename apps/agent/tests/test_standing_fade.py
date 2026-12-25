"""Standing arithmetic with a day duration independent of the active pack."""

from datetime import timedelta

import pytest

from standing_fade import effective_disposition

DAY = timedelta(hours=11)
TICK = timedelta(microseconds=1)


@pytest.mark.parametrize(
    ("tier", "elapsed", "expected"),
    [
        (1, 13 * DAY, "trusted"),
        (1, 14 * DAY - TICK, "trusted"),
        (1, 14 * DAY, "friendly"),
        (1, 28 * DAY, "neutral"),
        (1, 200 * DAY, "neutral"),
        (2, 7 * DAY - TICK, "trusted"),
        (2, 7 * DAY, "friendly"),
        (2, 14 * DAY, "neutral"),
        (None, 7 * DAY, "trusted"),
        (None, 14 * DAY, "friendly"),
    ],
)
def test_whole_intervals_stop_at_default(tier: int | None, elapsed: timedelta, expected: str) -> None:
    npc: dict[str, str | int] = {"default_disposition": "neutral"}
    if tier is not None:
        npc["tier"] = tier
    assert effective_disposition("trusted", npc, elapsed, DAY) == expected


@pytest.mark.parametrize(
    ("stored", "elapsed", "expected"),
    [
        ("hostile", 7 * DAY, "unfriendly"),
        ("hostile", 200 * DAY, "unfriendly"),
        ("unfriendly", 200 * DAY, "unfriendly"),
        ("neutral", -TICK, "neutral"),
    ],
)
def test_grudges_recede_and_negative_elapsed_leaves_standing_alone(
    stored: str, elapsed: timedelta, expected: str
) -> None:
    npc = {"tier": 2, "default_disposition": "unfriendly"}
    assert effective_disposition(stored, npc, elapsed, DAY) == expected
