"""Index the active scripted events of the process's pinned release."""

from collections.abc import Iterable

from content_retirement import is_retired
from world_schema import validate_world_row

_rows: dict[tuple[str, str | None], list[dict]] | None = None


def active(row: dict) -> bool:
    return row["type"] != "economic" and "held" not in row and not is_retired(row)


def install(rows: Iterable[dict]) -> None:
    global _rows
    index: dict[tuple[str, str | None], list[dict]] = {}
    for row in sorted(rows, key=lambda row: row["id"]):
        validate_world_row("event", "events.json", row["id"], row)
        trigger = row["trigger"]
        for moment in trigger["moments"]:
            index.setdefault((moment, trigger.get("location_id")), []).append(row)
    _rows = index


def is_loaded() -> bool:
    return _rows is not None


def candidates(moment: str, location_id: str, encounter_id: str | None) -> list[dict]:
    if _rows is None:
        raise RuntimeError("Authored events have not been installed")
    rows = [*_rows.get((moment, location_id), ()), *_rows.get((moment, None), ())]
    return sorted(
        (row for row in rows if row["trigger"].get("encounter_id", encounter_id) == encounter_id),
        key=lambda row: row["id"],
    )


async def load_event_rows() -> None:
    import db

    rows = await db.fetch_catalog(
        "SELECT id, data FROM events WHERE data->>'type' <> 'economic' "
        "AND NOT (data ? 'held') AND NOT (data ? 'retired')"
    )
    install(rows.values())
