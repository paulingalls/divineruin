"""Map metadata is shared by startup, reconnect and arrival packets."""

from collections.abc import Set

from content_retirement import is_retired


def map_locations(locations: dict[str, dict]) -> dict[str, dict]:
    return {
        identity: {"location_id": identity, **row["map_position"]}
        for identity, row in locations.items()
        if not is_retired(row)
    }


def visible_progress(progress: list[dict], location_ids: Set[str]) -> list[dict]:
    return [
        {**row, "connections": [destination for destination in row["connections"] if destination in location_ids]}
        for row in progress
        if row["location_id"] in location_ids
    ]
