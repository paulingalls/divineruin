"""Exercise formula terms unavailable to today's worker and month-scale precision."""

from decimal import Decimal

import pytest

from corruption_drift import Threshold, drift_corruption


def test_formula_applies_each_signed_term() -> None:
    level, _ = drift_corruption(
        Decimal(3),
        2,
        Decimal("0.14"),
        god_suppression=Decimal("0.05"),
        hollow_pressure=Decimal("0.03"),
        event_modifier=Decimal("0.01"),
    )
    assert level == Decimal("3.26")


@pytest.mark.parametrize(
    ("start", "base", "end", "line"),
    [
        ("3", "0.000115740740740741", "3.50000000000000112", "The bells go quiet."),
        ("4", "-0.000115740740740741", "3.49999999999999888", "The bells ring again."),
    ],
    ids=["rising", "falling"],
)
def test_month_of_ticks_matches_one_span_to_the_last_digit(start: str, base: str, end: str, line: str) -> None:
    thresholds = (Threshold(Decimal("3.5"), "The bells go quiet.", "The bells ring again."),)
    level = Decimal(start)
    rate = Decimal(base)
    crossings = []
    for tick in range(4320):
        level, reports = drift_corruption(level, 1, rate, thresholds)
        crossings.extend((tick + offset, line) for offset, line in reports)
    assert (level, crossings) == drift_corruption(Decimal(start), 4320, rate, thresholds)
    assert level == Decimal(end)
    assert crossings == [(4320, line)]
