import json
import random

import pytest
from combat.test_encounter_loot import PARTY_TIERS
from pack_files import pack_file

from encounter_loot import (
    generate_loot,
)

# The shipped Knight loot table supplies the named seed roll.
pytestmark = pytest.mark.pack_acceptance


def test_hollowed_knight_seeded_roll() -> None:
    path = pack_file("loot_tables.json")
    tables = {table["id"]: table for table in json.loads(path.read_text())}
    assert generate_loot(tables["loot_hollowed_knight"], "standard", PARTY_TIERS, random.Random(4)) == [
        {"item_id": "wrack_core", "quantity": 1},
        {"item_id": "hollow_ward_armor", "quantity": 1},
    ]
