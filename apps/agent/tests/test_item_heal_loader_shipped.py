import json

import pytest
from pack_files import pack_file

import db_content_queries

# Certifies authored item healing through the Python item reader.
pytestmark = pytest.mark.pack_acceptance


async def test_authored_heals_survive_python_item_loading(dev_db_pool):
    path = pack_file("items.json")
    rows = {row["id"]: row for row in json.loads(path.read_text()) if any(e["type"] == "heal" for e in row["effects"])}
    assert next(e["amount"] for e in rows["goodberry"]["effects"] if e["type"] == "heal") == "1d1"
    for item_id, row in rows.items():
        item = await db_content_queries.get_item(item_id)
        assert item is not None
        assert item["effects"] == row["effects"]
