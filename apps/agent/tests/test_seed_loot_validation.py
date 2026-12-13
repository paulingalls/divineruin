import copy
import json
import sys
from pathlib import Path

import pytest
from pack_files import pack_file

# Certifies authored loot residue and harvest descriptions through seeder validation.
pytestmark = pytest.mark.pack_acceptance

_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(_ROOT / "scripts"))
import seed_content  # type: ignore[import-not-found]  # noqa: E402
from loot_validation import loot_table_errors  # type: ignore[import-not-found]  # noqa: E402


def _table() -> dict:
    return {"id": "loot_probe", "drops": [{"item_id": "probe_item", "chance": 1.0, "quantity": 1}]}


@pytest.mark.parametrize(
    "drops,diagnostic",
    [
        (None, "None is not of type 'array'"),
        ([], "[] should be non-empty"),
        ("missing", "required property is missing"),
    ],
)
def test_empty_or_missing_drops_are_refused(drops, diagnostic):
    table = _table()
    if drops == "missing":
        del table["drops"]
    else:
        table["drops"] = drops
    assert loot_table_errors(table, None) == [("/drops", diagnostic)]


@pytest.mark.parametrize(
    "change,pointer,diagnostic",
    [
        ({"requires": ["crafting:expert"]}, "/requires/0", "not of type 'object'"),
        ({"requires": [{"skill": "crafting"}]}, "/requires/0/tier", "required property is missing"),
        ({"requires": [{"skill": "crafting", "tier": "expert", "note": "x"}]}, "/requires/0/note", "unknown property"),
        ({"chance": 1.5}, "/chance", "greater than the maximum"),
        ({"chance": "0.5"}, "/chance", "not of type 'number'"),
        ({"quantity": 0}, "/quantity", "less than the minimum"),
        ({"quantity": True}, "/quantity", "not of type 'integer'"),
    ],
)
def test_bad_drop_shape_names_field(change: dict, pointer: str, diagnostic: str) -> None:
    table = _table()
    table["drops"][0].update(change)
    errors = loot_table_errors(table, None)
    assert any(field == "/drops/0" + pointer and diagnostic in msg for field, msg in errors), errors


@pytest.mark.parametrize(
    "change,fragment",
    [
        ({"requires": [{"skill": "alchemy", "tier": "expert"}]}, "skill"),
        ({"requires": [{"skill": "crafting", "tier": "legendary"}]}, "tier"),
        ({"requires": [{"skill": "Crafting", "tier": "expert"}]}, "skill"),
        ({"quantity": "bad"}, "valid dice notation"),
        ({"quantity": "1d4-4"}, "positive minimum"),
    ],
)
def test_bad_drop_names_table_and_item(change: dict, fragment: str) -> None:
    table = _table()
    table["drops"][0].update(change)
    errors = loot_table_errors(table, None)
    assert any(fragment in f"{field}: {msg}" and "loot_probe" in msg and "probe_item" in msg for field, msg in errors)


@pytest.mark.parametrize("mark", ["thornwach", "Thornwatch Guard", 3, None])
def test_authored_stolen_mark_must_name_a_faction(mark) -> None:
    table = _table()
    table["drops"][0]["stolen_from"] = mark
    errors = loot_table_errors(table, {"thornwatch"})
    if isinstance(mark, str):
        expected = "Loot table 'loot_probe' drop 'probe_item' stolen_from"
        assert len(errors) == 1 and errors[0][0] == "drops[0].stolen_from" and errors[0][1].startswith(expected)
    else:
        assert errors == [("/drops/0/stolen_from", f"{mark!r} is not of type 'string'")]
    for valid in ("", "thornwatch"):
        table["drops"][0]["stolen_from"] = valid
        assert loot_table_errors(table, {"thornwatch"}) == []


def test_compound_requirement_and_dice_quantity_conform() -> None:
    table = _table()
    table["drops"][0].update(
        {
            "quantity": "1d4",
            "requires": [{"skill": "crafting", "tier": "expert"}, {"skill": "arcana", "tier": "trained"}],
        }
    )
    assert loot_table_errors(table, None) == []


def test_bad_hollow_residue_flag_is_refused() -> None:
    table = _table()
    table["hollow_residue"] = "true"
    assert loot_table_errors(table, None) == [("/hollow_residue", "'true' is not of type 'boolean'")]


def test_residue_tables_pin_authored_requirements() -> None:
    tables = {table["id"]: table for table in json.loads((pack_file("loot_tables.json")).read_text())}
    materials = {row["id"]: row for row in json.loads((pack_file("materials_catalog.json")).read_text())}
    residues = {
        "loot_hollow_drift": ("hollow_residue_t1", 0.4, 1),
        "loot_hollow_rend": ("rend_shard", 0.75, 1),
        "loot_hollowed_knight": ("wrack_core", 0.5, 1),
        "loot_hollow_warden": ("hollow_residue_t2", 1.0, 2),
    }
    assert materials["rend_shard"]["tier"] == 2
    assert materials["wrack_core"]["tier"] == 3
    for table_id, (item_id, chance, quantity) in residues.items():
        table = tables[table_id]
        assert table["hollow_residue"] is True
        assert [
            drop["item_id"]
            for drop in table["drops"]
            if drop["item_id"] in {"hollow_residue_t1", "hollow_residue_t2", "rend_shard", "wrack_core"}
        ] == [item_id]
        residue = next(drop for drop in table["drops"] if drop["item_id"] == item_id)
        assert residue["chance"] == chance
        assert residue["quantity"] == quantity
        assert residue["requires"] == [{"skill": "crafting", "tier": "expert"}]


def test_harvested_material_descriptions_are_not_filler() -> None:
    materials = json.loads((pack_file("materials_catalog.json")).read_text())
    harvested = [row for row in materials if row["source"].startswith("Harvested from")]
    assert {"eel_oil", "lightning_gland", "eel_skin"} <= {row["id"] for row in harvested}
    for row in harvested:
        assert "harvested from" not in row["description"].lower(), row["id"]


class _Connection:
    def __init__(self, table: dict):
        self.table = table

    async def fetch(self, sql: str, *args):
        if "FROM loot_tables" in sql:
            return [{"id": self.table["id"], "data": json.dumps(self.table)}]
        if "FROM items" in sql:
            items = json.loads(pack_file("items.json").read_text())
            flask = next(row for row in items if row["id"] == "crystal_flask")
            return [{"id": key, "data": json.dumps(flask | {"id": key})} for key in ("probe_item", "crystal_flask")]
        if "FROM materials_catalog" in sql:
            materials = json.loads(pack_file("materials_catalog.json").read_text())
            ore = next(row for row in materials if row["id"] == "iron_ore")
            return [{"id": key, "data": json.dumps(ore | {"id": key})} for key in ("iron_ore", "crystal_flask")]
        if "FROM factions" in sql:
            return [{"id": "thornwatch", "data": "{}"}]
        return []


@pytest.mark.parametrize(
    "drop_id,expected",
    [("probe_item", None), ("iron_ore", None), ("missing_drop", "unknown"), ("crystal_flask", "ambiguous")],
)
async def test_seed_loot_drop_has_exactly_one_catalog(drop_id: str, expected: str | None) -> None:
    table = _table()
    table["drops"][0]["item_id"] = drop_id
    errors = await seed_content.validate(_Connection(table))
    loot_errors = [error for error in errors if error.startswith("loot_tables.json: loot_probe:")]
    if expected:
        assert any(drop_id in error and expected in error for error in loot_errors), loot_errors
    else:
        assert loot_errors == []


@pytest.mark.parametrize(
    "change",
    [
        {"requires": "crafting:expert"},
        {"requires": [{"skill": "missing", "tier": "expert"}]},
        {"requires": [{"skill": "crafting", "tier": "missing"}]},
    ],
)
async def test_seed_refuses_bad_requirement(change: dict) -> None:
    table = copy.deepcopy(_table())
    table["drops"][0].update(change)
    errors = await seed_content.validate(_Connection(table))
    if isinstance(change["requires"], str):
        assert "loot_tables.json: loot_probe: /drops/0/requires: 'crafting:expert' is not of type 'array'" in errors
    else:
        assert any("loot_probe" in e and "probe_item" in e for e in errors), errors
