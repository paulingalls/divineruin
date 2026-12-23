"""Map metadata is shared by startup, reconnect and arrival packets."""

from content_retirement import is_retired


def map_locations(locations: dict[str, dict]) -> dict[str, dict]:
    return {
        identity: {"location_id": identity, **row["map_position"]}
        for identity, row in locations.items()
        if not is_retired(row)
    }


def visible_progress(progress: list[dict], locations: dict[str, dict]) -> list[dict]:
    retired = {identity for identity, row in locations.items() if is_retired(row)}
    return [
        {**row, "connections": [destination for destination in row["connections"] if destination not in retired]}
        for row in progress
        if row["location_id"] not in retired
    ]
