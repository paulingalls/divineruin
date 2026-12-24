"""Calendar-independent phase and price effects of a market occurrence."""

from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from typing import Literal

Phase = Literal["active", "recovering", "over"]


@dataclass(frozen=True)
class MarketPhase:
    start_day: int
    active_days: int
    recovery_days: int
    today: int

    @property
    def active_end(self) -> int:
        return self.start_day + self.active_days

    @property
    def end_day(self) -> int:
        return self.active_end + self.recovery_days

    @property
    def phase(self) -> Phase:
        if self.start_day <= self.today < self.active_end:
            return "active"
        if self.active_end <= self.today < self.end_day:
            return "recovering"
        return "over"

    @property
    def active_remaining(self) -> int:
        return self.active_end - self.today if self.phase == "active" else 0

    def multiplier(self, multipliers: Mapping[str, int | float], tag: str) -> Fraction:
        phase = self.phase
        if phase == "over":
            return Fraction(1)
        full = Fraction(str(multipliers.get(tag, 1)))
        if phase == "active":
            return full
        return full + (1 - full) * Fraction(self.today - self.active_end, self.recovery_days)
