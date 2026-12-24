"""Match regional market occurrences to an item's pinned economic tags."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from fractions import Fraction
from math import prod

from market_phase import LivePhase, MarketPhase, Occurrence


@dataclass(frozen=True)
class MarketMatch:
    occurrence: Occurrence
    phase: LivePhase
    tag: str
    factor: Fraction


@dataclass(frozen=True)
class MarketPrice:
    matches: tuple[MarketMatch, ...] = ()

    @property
    def multiplier(self) -> Fraction:
        return prod((match.factor for match in self.matches), start=Fraction(1))

    @property
    def has_surplus(self) -> bool:
        return any(match.factor < 1 for match in self.matches)


def live_occurrences(
    occurrences: Iterable[Occurrence], today: int
) -> Iterator[tuple[Occurrence, MarketPhase, LivePhase]]:
    for event in occurrences:
        timing = event.on(today)
        phase = timing.phase
        if phase == "over":
            continue
        yield event, timing, phase


def match_market(tags: Iterable[str], occurrences: Iterable[Occurrence], today: int) -> MarketPrice:
    item_tags = set(tags)
    matches = []
    for event, timing, phase in live_occurrences(occurrences, today):
        rates = event.data["multipliers"]
        factors = {tag: timing.multiplier(rates, tag) for tag in sorted(item_tags.intersection(rates))}
        if factors:
            tag = max(factors, key=lambda tag: abs(factors[tag] - 1))
            matches.append(MarketMatch(event, phase, tag, factors[tag]))
    return MarketPrice(tuple(matches))
