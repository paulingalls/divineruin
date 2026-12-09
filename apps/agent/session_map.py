"""Map metadata is shared by startup, reconnect and arrival packets."""


def map_locations(locations: dict[str, dict]) -> dict[str, dict]:
    return {identity: {"location_id": identity, **row["map_position"]} for identity, row in locations.items()}
