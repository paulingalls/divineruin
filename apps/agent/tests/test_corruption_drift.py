"""Exercise formula terms unavailable to today's worker and month-scale precision."""

from decimal import Decimal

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


def test_month_of_ticks_matches_one_span_to_the_last_digit() -> None:
    base = Decimal("0.000115740740740741")
    thresholds = (Threshold(Decimal("3.5"), "The bells go quiet.", "The bells ring again."),)
    level = Decimal(3)
    crossings = []
    for tick in range(4320):
        level, reports = drift_corruption(level, 1, base, thresholds)
        crossings.extend((tick + offset, line) for offset, line in reports)
    assert (level, crossings) == drift_corruption(Decimal(3), 4320, base, thresholds)
    assert level == Decimal("3.50000000000000112")
    assert crossings == [(4320, "The bells go quiet.")]
