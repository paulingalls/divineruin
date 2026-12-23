import sys
from pathlib import Path

import pytest
from pack_files import pack_file

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
from content_check import load_tree, validate_rows  # type: ignore[import-not-found]

pytestmark = pytest.mark.pack_acceptance


def test_unknown_resource_type_is_flagged():
    snapshot, read_errors = load_tree(pack_file(""))
    assert not read_errors
    node = snapshot["gathering_nodes.json"][0]
    node["resource_type"] = "moon_cheese"
    errors, _ = validate_rows(snapshot, check_assets=False)
    assert any(node["id"] in error and "moon_cheese" in error for error in errors), errors


def test_unknown_resource_table_material_is_flagged():
    snapshot, read_errors = load_tree(pack_file(""))
    assert not read_errors
    location = next(row for row in snapshot["locations.json"] if row["id"] == "greyvale_wilderness_north")
    location["resource_table"] = {"common": ["medicinal_herb"], "rare": ["unobtanium"]}
    errors, _ = validate_rows(snapshot, check_assets=False)
    assert any(location["id"] in error and "unobtanium" in error for error in errors), errors
