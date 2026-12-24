"""Match regional market occurrences to an item's pinned economic tags."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from fractions import Fraction
from math import prod

from market_phase import LivePhase, MarketEntry, MarketPhase, Occurrence


@dataclass(frozen=True)
class MarketMatch:
    occurrence: Occurrence
    phase: LivePhase
    tag: str
    factor: Fraction

    @property
    def is_surplus(self) -> bool:
        return self.factor < 1


@dataclass(frozen=True)
class MarketPrice:
    matches: tuple[MarketMatch, ...] = ()

    @property
    def multiplier(self) -> Fraction:
        return prod((match.factor for match in self.matches), start=Fraction(1))

    @property
    def has_surplus(self) -> bool:
        return any(match.is_surplus for match in self.matches)

    def narration(self, *, surplus_only: bool = False) -> list[MarketEntry]:
        return [
            match.occurrence.narration(match.phase) for match in self.matches if not surplus_only or match.is_surplus
        ]


def market_field(entries: list[MarketEntry]) -> dict[str, list[MarketEntry]]:
    return {"market": entries} if entries else {}


def regional_market(occurrences: Iterable[Occurrence], today: int) -> list[MarketEntry]:
    return [event.narration(phase) for event, _, phase in live_occurrences(occurrences, today)]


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
