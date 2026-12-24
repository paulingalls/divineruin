"""Select media in reach of the party without crossing a second region border."""

from collections.abc import Collection, Mapping

from content_retirement import is_retired
from exit_policy import ExitFacts, exit_allowed


def order_media(
    current_id: str,
    locations: Mapping[str, dict],
    art_ids: Collection[str],
    members: Mapping[str, ExitFacts],
) -> list[str]:
    live = {identity: row for identity, row in locations.items() if not is_retired(row)}
    if current_id not in live:
        return []
    region = live[current_id]["region"]

    def neighbors(identity: str) -> list[str]:
        return [
            entry["destination"]
            for entry in live[identity]["exits"].values()
            if entry["destination"] in live and exit_allowed(entry.get("requires"), members)
        ]

    def reachable(seeds: list[str]) -> set[str]:
        visited = set(seeds)
        pending = list(seeds)
        while pending:
            origin = pending.pop()
            for destination in neighbors(origin):
                if destination not in visited and live[destination]["region"] == live[origin]["region"]:
                    visited.add(destination)
                    pending.append(destination)
        return visited

    local = reachable([current_id])
    adjacent = reachable([identity for identity in neighbors(current_id) if live[identity]["region"] != region])
    ids: dict[str, None] = {}
    for identity in [current_id, *sorted(local - {current_id}), *sorted(adjacent)]:
        place = live[identity]
        for sound in (place.get("ambient_sounds"), place.get("ambient_sounds_night")):
            if sound:
                ids[sound] = None
        if identity in art_ids:
            ids[identity] = None
    return list(ids)
