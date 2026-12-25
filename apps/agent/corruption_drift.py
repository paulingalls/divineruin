"""Calculate regional corruption and the tick at which each threshold is crossed."""

from dataclasses import dataclass
from decimal import Decimal, Inexact, localcontext
from fractions import Fraction
from math import ceil, floor


@dataclass(frozen=True, slots=True)
class Threshold:
    level: Decimal
    rise: str
    fall: str


def drift_corruption(
    current: Decimal,
    ticks: int,
    base_drift: Decimal,
    thresholds: tuple[Threshold, ...] = (),
    *,
    god_suppression: Decimal = Decimal(0),
    hollow_pressure: Decimal = Decimal(0),
    event_modifier: Decimal = Decimal(0),
) -> tuple[Decimal, list[tuple[int, str]]]:
    terms = (current, base_drift, god_suppression, hollow_pressure, event_modifier)
    with localcontext() as context:
        # Align the terms and leave room for multiplication and carries before clamping.
        context.prec = (
            max(term.adjusted() for term in terms)
            - min(int(term.as_tuple().exponent) for term in terms)
            + len(str(ticks))
            + 3
        )
        context.traps[Inexact] = True
        step = base_drift - god_suppression + hollow_pressure + event_modifier
        level = max(Decimal(0), min(Decimal(10), current + ticks * step))

    # Fraction preserves which side of an integer a crossing offset falls on.
    start = Fraction(current)
    stride = Fraction(step)
    if stride > 0:
        return level, [
            (ceil((Fraction(threshold.level) - start) / stride), threshold.rise)
            for threshold in sorted(thresholds, key=lambda threshold: threshold.level)
            if current < threshold.level <= level
        ]
    if stride < 0:
        return level, [
            (floor((start - Fraction(threshold.level)) / -stride) + 1, threshold.fall)
            for threshold in sorted(thresholds, key=lambda threshold: threshold.level, reverse=True)
            if level < threshold.level <= current
        ]
    return level, []
