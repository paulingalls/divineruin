import sys
from pathlib import Path

import pytest
from pack_files import pack_file

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
from content_check import load_tree, validate_rows  # type: ignore[import-not-found]


@pytest.mark.parametrize("tier", [None, 0, 5, 1.5, "2"])
def test_catalog_rejects_invalid_enemy_tier(tier):
    snapshot, read_errors = load_tree(pack_file(""))
    assert not read_errors
    creature_id = snapshot["encounter_templates.json"][0]["enemies"][0]["creature_id"]
    creature = next(row for row in snapshot["creatures.json"] if row["id"] == creature_id)
    if tier is None:
        del creature["tier"]
    else:
        creature["tier"] = tier
    errors, _ = validate_rows(snapshot, check_assets=False)
    assert any(error.startswith(f"creatures.json: {creature_id}: /tier:") for error in errors), errors
