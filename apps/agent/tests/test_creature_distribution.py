import json

import pytest
from pack_files import pack_file

# Checks tactics and morale across all authored non-Hollow creatures.
pytestmark = pytest.mark.pack_acceptance

CREATURES = pack_file("creatures.json")


def test_non_hollow_creatures_have_distinct_behavior():
    assert CREATURES.is_file()
    rows = json.loads(CREATURES.read_text())
    assert isinstance(rows, list) and rows
    non_hollow = [row for row in rows if row["category"] != "hollow"]
    assert non_hollow
    for field in ("tactics", "morale"):
        assert len({row["behavior"][field] for row in non_hollow}) == len(non_hollow), field
