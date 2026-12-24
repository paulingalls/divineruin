"""Prices read exact tag multipliers from the market phase rules."""

from fractions import Fraction

from market_phase import MarketPhase


def test_multiplier_holds_then_recovers_to_neutral() -> None:
    rates = {"travel": 1.6}
    assert [MarketPhase(1, 3, 2, day).multiplier(rates, "travel") for day in range(7)] == [
        Fraction(1),
        Fraction(8, 5),
        Fraction(8, 5),
        Fraction(8, 5),
        Fraction(8, 5),
        Fraction(13, 10),
        Fraction(1),
    ]


def test_discount_uses_exact_fractional_progress() -> None:
    phase = MarketPhase(1, 1, 3, 3)
    assert phase.multiplier({"travel": 0.8}, "travel") == Fraction(13, 15)
    assert phase.multiplier({"travel": 0.8}, "imported") == 1
