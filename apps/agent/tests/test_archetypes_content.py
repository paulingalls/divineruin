import json

import pytest
from pack_files import pack_file

from creation_classes import CLASSES

ARCHETYPES_JSON = pack_file("archetypes.json")

EXPECTED_IDS = {
    "warrior",
    "guardian",
    "skirmisher",
    "mage",
    "artificer",
    "seeker",
    "druid",
    "beastcaller",
    "warden",
    "cleric",
    "paladin",
    "oracle",
    "rogue",
    "spy",
    "whisper",
    "bard",
    "diplomat",
    "marshal",
}


@pytest.fixture(scope="module")
def archetypes() -> dict[str, dict]:
    rows = json.loads(ARCHETYPES_JSON.read_text())
    assert isinstance(rows, list), "archetypes.json must be a top-level array"
    by_id = {row["id"]: row for row in rows}
    assert len(by_id) == len(rows), "duplicate archetype id in archetypes.json"
    return by_id


def test_all_18_archetypes_present(archetypes):
    assert set(archetypes) == EXPECTED_IDS
    assert set(archetypes) == set(CLASSES)
