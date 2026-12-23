"""Exercise retirement admission through release checks and atomic seed."""

import json
from pathlib import Path

import pytest
from acceptance._seed_snapshot import release_history
from acceptance.release_snapshot_fixtures import apply, replace_row
from acceptance.release_snapshot_fixtures import authored_release as authored_release


@pytest.mark.parametrize(
    ("catalog", "identity", "mark", "field"),
    [
        ("items", "ward_stone", True, "/retired"),
        ("recipes", "ward_stone", {"extra": True}, "/retired/extra"),
        ("locations", "fixture_fallow", {}, "/retired/successor"),
        ("locations", "fixture_fallow", {"successor": "missing_place"}, "retired.successor"),
        ("locations", "fixture_fallow", {"successor": "fixture_fallow"}, "retired.successor"),
    ],
)
def test_retirement_mark_is_checked(
    authored_release: Path, capsys: pytest.CaptureFixture[str], catalog: str, identity: str, mark: object, field: str
) -> None:
    import content_check  # type: ignore[import-not-found]

    replace_row(authored_release, catalog, identity, retired=mark)
    assert content_check.main() == 1
    assert f"{catalog}.json: {identity}: {field}:" in capsys.readouterr().out


async def test_retired_recipe_can_keep_its_output(authored_release: Path, fresh_migrated_db: str, capsys) -> None:
    pack = authored_release
    replace_row(pack, "items", "ward_stone", retired={})
    with pytest.raises(SystemExit) as refusal:
        await apply(fresh_migrated_db)
    assert refusal.value.code == 1
    assert "recipes.json: ward_stone: /output_item: retired items reference 'ward_stone'" in capsys.readouterr().out
    assert await release_history(fresh_migrated_db) == []

    replace_row(pack, "recipes", "ward_stone", retired={})
    await apply(fresh_migrated_db)


async def test_retired_location_needs_no_return_exit(authored_release: Path, fresh_migrated_db: str) -> None:
    content = authored_release
    path = content / "locations.json"
    rows = json.loads(path.read_text())
    for row in rows:
        row["exits"] = {
            direction: route for direction, route in row["exits"].items() if route["destination"] != "fixture_fallow"
        }
    path.write_text(json.dumps(rows))
    replace_row(content, "locations", "fixture_fallow", retired={"successor": "fixture_road"})
    await apply(fresh_migrated_db)
