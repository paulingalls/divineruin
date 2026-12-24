"""Relationships between schema-admitted economic event rows."""

from collections.abc import Iterator, Mapping
from typing import get_args

from aethos_clock import Season

_SEASONS = frozenset(get_args(Season))


def market_row_errors(events: Mapping[str, dict]) -> Iterator[tuple[str, str, str]]:
    dependencies: dict[str, str] = {}
    for identity, event in events.items():
        if event["type"] != "economic":
            continue
        market = event["market"]
        if market["active_min_days"] > market["active_max_days"]:
            yield identity, "/market/active_min_days", "minimum active days exceeds maximum"
        for index, season in enumerate(market.get("seasons", ())):
            if season not in _SEASONS:
                yield identity, f"/market/seasons/{index}", f"unknown season {season!r}"
        if "during" in market:
            parent = market["during"]
            dependencies[identity] = parent
            if parent in events and events[parent]["type"] != "economic":
                yield identity, "/market/during", f"event {parent!r} is not economic"

    checked: set[str] = set()
    for identity in dependencies:
        path: dict[str, int] = {}
        current = identity
        while current in dependencies and current not in checked:
            if current in path:
                for member in list(path)[path[current] :]:
                    yield member, "/market/during", "cyclic market dependency"
                break
            path[current] = len(path)
            current = dependencies[current]
        checked.update(path)
