"""Resolve place retirement against one pinned catalog."""

from content_retirement import is_retired


def retired_successor(location_id: str | None, locations: dict[str, dict]) -> str | None:
    row = locations.get(location_id) if location_id else None
    return row["retired"]["successor"] if row is not None and is_retired(row) else None


def relocation_cue(
    name: str,
    move: tuple[str, str] | None,
    destination_id: str | None,
    current_id: str | None,
    locations: dict[str, dict],
) -> str:
    cues = []
    if move is not None:
        origin_id, successor_id = move
        old, new = locations[origin_id]["name"], locations[successor_id]["name"]
        cues.append(f"Tell {name} once that they are now in {new} because {old} is no longer reachable.")
    if destination_id is not None:
        successor = locations[destination_id]
        cues.append(f"Tell {name} their journey now leads to {successor['name']} ('{destination_id}').")
        if destination_id != current_id and successor.get("navigation"):
            cues.append(f"If they continue the journey, use travel with destination_id '{destination_id}'.")
    return " ".join(cues)
