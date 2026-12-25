"""Index the active scripted events of the process's pinned release."""

from collections.abc import Iterable

from content_retirement import is_retired
from world_schema import validate_world_row

_rows: dict[tuple[str, str | None], list[dict]] | None = None
_offers: dict[str, list[dict]] = {}
_choices: dict[str, dict] = {}


def active(row: dict) -> bool:
    return row["type"] != "economic" and "held" not in row and not is_retired(row)


def scene_key(scene_id: str) -> str:
    return scene_id.removeprefix("scene_")


def report_choice(scene_id: str) -> str:
    return f"{scene_key(scene_id)}_report"


def report_scene(choice: str) -> dict | None:
    return _choices.get(choice)


def offers_at(location_id: str) -> tuple[dict, ...]:
    return tuple(_offers.get(location_id, ()))


def install(rows: Iterable[dict], scenes: Iterable[dict] = ()) -> None:
    global _rows, _offers, _choices
    offers: dict[str, list[dict]] = {}
    choices = {}
    by_id = {}
    for scene in scenes:
        if is_retired(scene):
            continue
        validate_world_row("scene", "scenes.json", scene["id"], scene)
        by_id[scene["id"]] = scene
        if "offer" not in scene:
            continue
        choice = report_choice(scene["id"])
        if choice in choices:
            raise ValueError(f"scenes.json: {scene['id']}: /id: duplicate scene choice {choice}")
        choices[choice] = scene
        offers.setdefault(scene["offer"]["location_id"], []).append(scene)
    index: dict[tuple[str, str | None], list[dict]] = {}
    for row in sorted(rows, key=lambda row: row["id"]):
        validate_world_row("event", "events.json", row["id"], row)
        trigger = row["trigger"]
        for moment in trigger["moments"]:
            location = trigger.get("location_id")
            if scene_id := row.get("scene_id"):
                if scene_id not in by_id:
                    raise ValueError(f"events.json: {row['id']}: /scene_id: missing active scene {scene_id}")
                scene = by_id[scene_id]
                row = {**row, "scene": scene}
                if "scene_action" not in row:
                    offer = scene["offer"]
                    location = offer["location_id"]
                    if moment != "place_left":
                        row["encounter_binding"] = offer["encounter_id"]
            index.setdefault((moment, location), []).append(row)
    _rows, _offers, _choices = index, offers, choices


def is_loaded() -> bool:
    return _rows is not None


def candidates(moment: str, location_id: str, encounter_id: str | None) -> list[dict]:
    if _rows is None:
        raise RuntimeError("Authored events have not been installed")
    rows = [*_rows.get((moment, location_id), ()), *_rows.get((moment, None), ())]
    return sorted(
        (
            row
            for row in rows
            if row.get("encounter_binding", row["trigger"].get("encounter_id", encounter_id)) == encounter_id
        ),
        key=lambda row: row["id"],
    )


async def load_event_rows() -> None:
    import db

    rows = await db.fetch_catalog(
        "SELECT id, data FROM events WHERE data->>'type' <> 'economic' "
        "AND NOT (data ? 'held') AND NOT (data ? 'retired')"
    )
    scenes = await db.fetch_catalog("SELECT id, data FROM scenes")
    install(rows.values(), scenes.values())
