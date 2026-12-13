"""Add scripts to the import path because it is outside the agent package."""

import json
import sys
from pathlib import Path

import pytest
from pack_files import pack_file

# Certifies references in the full authored gathering catalog.
pytestmark = pytest.mark.pack_acceptance

_SCRIPTS_DIR = Path(__file__).resolve().parents[3] / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import seed_content  # type: ignore[import-not-found]  # noqa: E402

CONTENT = pack_file("")


def catalog_rows(name: str) -> list[dict]:
    rows = json.loads((CONTENT / f"{name}.json").read_text())
    return [{"id": row["id"], "data": json.dumps(row)} for row in rows]


class _FakeConn:
    def __init__(self, tables: dict[str, list[dict]]):
        self._tables = tables

    async def fetch(self, sql: str, *args):
        table = sql.split("FROM ")[1]
        return self._tables[table] if table in self._tables else catalog_rows(table)


def _loc(loc_id: str, *, resource_table=None) -> dict:
    base = next(row for row in catalog_rows("locations") if row["id"] == "greyvale_wilderness_north")
    data = dict(json.loads(base["data"]), id=loc_id, exits={})
    data["map_position"].update(x=123, y=321)
    if resource_table is not None:
        data["resource_table"] = resource_table
    return {"id": loc_id, "data": json.dumps(data)}


def _node(node_id: str, *, location_id: str, resource_type: str) -> dict:
    base = json.loads(catalog_rows("gathering_nodes")[0]["data"])
    return {
        "id": node_id,
        "data": json.dumps(dict(base, id=node_id, location_id=location_id, resource_type=resource_type)),
    }


def _base_tables(nodes: list[dict], *, resource_table=None) -> dict[str, list[dict]]:
    return {
        "locations": [*catalog_rows("locations"), _loc("greyvale_north", resource_table=resource_table)],
        "gathering_nodes": nodes,
    }


async def test_clean_gathering_refs_produce_no_errors():
    conn = _FakeConn(_base_tables([_node("n1", location_id="greyvale_north", resource_type="medicinal_herb")]))
    errors = await seed_content.validate(conn)
    assert errors == []


async def test_unknown_resource_type_is_flagged():
    conn = _FakeConn(_base_tables([_node("n_bad", location_id="greyvale_north", resource_type="moon_cheese")]))
    errors = await seed_content.validate(conn)
    assert any("n_bad" in e and "moon_cheese" in e for e in errors), errors


async def test_unknown_location_id_is_flagged():
    conn = _FakeConn(_base_tables([_node("n_loc", location_id="nowhere", resource_type="iron_ore")]))
    errors = await seed_content.validate(conn)
    assert any("n_loc" in e and "nowhere" in e for e in errors), errors


async def test_unknown_resource_table_material_is_flagged():
    conn = _FakeConn(
        _base_tables(
            [_node("n1", location_id="greyvale_north", resource_type="iron_ore")],
            resource_table={"common": ["medicinal_herb"], "rare": ["unobtanium"]},
        )
    )
    errors = await seed_content.validate(conn)
    assert any("greyvale_north" in e and "unobtanium" in e for e in errors), errors
