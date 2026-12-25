"""Scratch catalog changes for world admission checks."""

import json
from pathlib import Path


def author_terrain_errors(pack: Path) -> list[dict]:
    path = pack / "locations.json"
    rows = json.loads(path.read_text())
    invalid_rows = [row for row in rows if row["region_type"] == "city"][:5]
    invalid_rows[0].pop("terrain", None)
    for row, value in zip(invalid_rows[1:], ["unknown_terrain", "mountain", None, 42], strict=True):
        row["terrain"] = value
    path.write_text(json.dumps(rows))
    return invalid_rows


def assert_terrain_errors(output: str, invalid_rows: list[dict]) -> None:
    for row, fragments in zip(
        invalid_rows,
        [
            ("/terrain", "required property"),
            ("unknown_terrain",),
            ("mountain", "city", "wilderness"),
            ("terrain", "None"),
            ("terrain", "42"),
        ],
        strict=True,
    ):
        diagnostic = next(
            line for line in output.splitlines() if row["id"] in line and all(part in line for part in fragments)
        )
        assert diagnostic
