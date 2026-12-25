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


def author_weather_errors(pack: Path) -> list[tuple[str, str, str, str]]:
    path = pack / "regions.json"
    regions = json.loads(path.read_text())
    seasons = ("spring", "summer", "autumn", "winter")
    kinds = [{"id": "rain", "line": "Rain taps on stone."}, {"id": "mist", "line": "Fog dampens the air."}]

    def example() -> dict:
        return {
            "kinds": [kind.copy() for kind in kinds],
            "seasons": {season: {"hold": 0, "weights": {"rain": 0, "mist": 1}} for season in seasons},
        }

    errors = []
    for name, field, message in (
        ("unknown_kind", "/weather/seasons/spring/weights/snow", "unknown kind"),
        ("missing_season", "/weather/seasons/spring", "missing season"),
        ("zero_weights", "/weather/seasons/spring/weights", "expected positive total weight"),
        ("duplicate_kind", "/weather/kinds/2/id", "duplicate kind"),
        ("unknown_season", "/weather/seasons/monsoon", "unknown season"),
    ):
        weather = example()
        match name:
            case "unknown_kind":
                weather["seasons"]["spring"]["weights"]["snow"] = 1
            case "missing_season":
                del weather["seasons"]["spring"]
            case "zero_weights":
                weather["seasons"]["spring"]["weights"]["mist"] = 0
            case "duplicate_kind":
                weather["kinds"].append(kinds[0].copy())
            case "unknown_season":
                weather["seasons"]["monsoon"] = weather["seasons"]["spring"].copy()
        identity = f"weather_{name}"
        regions.append({"id": identity, "name": "Weather test", "gathering_dc": 10, "weather": weather})
        errors.append(("regions", identity, field, message))

    control = example()
    control["seasons"]["summer"]["hold"] = 1
    next(row for row in regions if row["id"] == "fixture_isle")["weather"] = control
    regions.append(
        {
            "id": "duplicate_corruption_level",
            "name": "Hollow test",
            "gathering_dc": 10,
            "corruption": {
                "start": 3,
                "base_drift": 0.5,
                "thresholds": [
                    {"level": 4, "rise": "The bells fade.", "fall": "The bells return."},
                    {"level": 4, "rise": "A hum begins.", "fall": "The hum fades."},
                ],
            },
        }
    )
    errors.append(("regions", "duplicate_corruption_level", "/corruption/thresholds/1/level", "duplicate level"))
    path.write_text(json.dumps(regions))

    path = pack / "locations.json"
    locations = json.loads(path.read_text())
    for row in locations:
        if row["id"] in ("fixture_cave", "fixture_crag_pass"):
            row["open_sky"] = True
    path.write_text(json.dumps(locations))
    errors.append(("locations", "fixture_cave", "/open_sky", "underground terrain"))
    return errors


def assert_weather_errors(output: str, errors: list[tuple[str, str, str, str]]) -> None:
    for table, identity, path, message in errors:
        assert f"{table}.json: {identity}: {path}: {message}" in output, output
    assert "regions.json: fixture_isle:" not in output, output
    assert "locations.json: fixture_crag_pass:" not in output, output
    assert "locations.json: fixture_depths:" not in output, output
