import json
import sys

import pytest
from acceptance._spatial_helpers import AREA_CASES, add_movement_areas
from pack_files import pack_file
from test_encounter_references import CASES, ROOT, _placed

sys.path.insert(0, str(ROOT / "scripts"))
from content_check import load_tree, validate_rows  # type: ignore[import-not-found]

# Certifies the full authored encounter corpus and its reference guards.
pytestmark = pytest.mark.pack_acceptance


@pytest.fixture
def snapshot():
    rows, read_errors = load_tree(pack_file(""))
    assert not read_errors
    return rows


@pytest.mark.parametrize(
    "valid,areas",
    [
        pytest.param(group == "valid", areas, id=name)
        for group, cases in AREA_CASES.items()
        for name, areas in cases.items()
    ],
)
def test_catalog_movement_areas(snapshot, valid, areas):
    encounters = snapshot["encounter_templates.json"]
    index = next(i for i, row in enumerate(encounters) if row["id"] == "ruins_mawling_pair")
    encounters[index] = add_movement_areas(encounters[index], areas)
    errors, _ = validate_rows(snapshot, check_assets=False)
    if valid:
        assert errors == []
    else:
        prefix = "encounter_templates.json: ruins_mawling_pair: "
        diagnostics = (
            prefix + "/scene_placement/movement_areas",
            prefix + "scene: A rectangular section needs positive x and y dimensions at one height",
            prefix + "scene: Invalid movement area exclusions",
        )
        assert any(error.startswith(diagnostics) for error in errors), errors


@pytest.mark.parametrize("field,value", [("tier", True), ("category", ""), ("loot_table_id", "unknown")])
def test_catalog_loot_and_tier_guards(snapshot, field, value):
    creature_id = snapshot["encounter_templates.json"][0]["enemies"][0]["creature_id"]
    row = next(row for row in snapshot["creatures.json"] if row["id"] == creature_id)
    row[field] = value
    errors, _ = validate_rows(snapshot, check_assets=False)
    diagnostic = "loot_table_id" if field == "loot_table_id" else f"/{field}"
    assert any(error.startswith(f"creatures.json: {creature_id}: {diagnostic}:") for error in errors), errors


@pytest.mark.parametrize("filename", ["encounter_templates.json", "creatures.json"])
def test_catalog_empty_reference_corpora(snapshot, filename):
    snapshot[filename] = []
    errors, _ = validate_rows(snapshot, check_assets=False)
    assert any(error.startswith(f"{filename}: <file>: /: expected nonempty world corpus") for error in errors), errors


@pytest.mark.parametrize(
    "case",
    json.loads((ROOT / "packages/shared/fixtures/encounter_testimony.json").read_text()),
    ids=lambda case: case["name"],
)
def test_testimony_at_catalog_boundary(snapshot, case):
    row = _placed({**CASES["valid"][0], **case["fields"]})
    snapshot["encounter_templates.json"].append(row)
    errors, _ = validate_rows(snapshot, check_assets=False)
    if error := case.get("error"):
        assert any("fixture" in diagnostic and error in diagnostic for diagnostic in errors), errors
    else:
        assert errors == []
