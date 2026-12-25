"""Select media in reach of the party without crossing a second region border."""

from collections.abc import Callable, Collection, Iterator, Mapping

from content_retirement import is_retired
from exit_policy import GateFacts, Requirement, blocking_gate


def _walk(current_id: str, locations: Mapping[str, dict], usable: Callable[[dict, dict], bool]) -> list[str]:
    live = {identity: row for identity, row in locations.items() if not is_retired(row)}
    if current_id not in live:
        return []

    def neighbors(identity: str, *, local: bool) -> list[str]:
        return [
            entry["destination"]
            for entry in live[identity]["exits"].values()
            if entry["destination"] in live
            and (live[entry["destination"]]["region"] == live[identity]["region"]) == local
            and usable(entry, live[entry["destination"]])
        ]

    def reachable(seeds: list[str]) -> set[str]:
        visited = set(seeds)
        pending = list(seeds)
        while pending:
            origin = pending.pop()
            for destination in neighbors(origin, local=True):
                if destination not in visited:
                    visited.add(destination)
                    pending.append(destination)
        return visited

    local = reachable([current_id])
    adjacent = reachable(neighbors(current_id, local=False))
    return [current_id, *sorted(local - {current_id}), *sorted(adjacent)]


def media_candidates(current_id: str, locations: Mapping[str, dict]) -> Iterator[Requirement]:
    candidates: list[Requirement] = []

    def collect_all(edge: dict, destination: dict) -> bool:
        candidates.extend(row["requires"] for row in (edge, destination) if "requires" in row)
        return True

    _walk(current_id, locations, collect_all)
    yield from candidates


def order_media(
    current_id: str, locations: Mapping[str, dict], art_ids: Collection[str], facts: GateFacts
) -> list[str]:
    ids: dict[str, None] = {}
    for identity in _walk(current_id, locations, lambda edge, place: blocking_gate(edge, place, facts) is None):
        place = locations[identity]
        for sound in (place.get("ambient_sounds"), place.get("ambient_sounds_night")):
            if sound:
                ids[sound] = None
        if identity in art_ids:
            ids[identity] = None
    return list(ids)
