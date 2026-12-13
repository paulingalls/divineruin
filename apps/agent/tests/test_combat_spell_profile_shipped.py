import json

import pytest
from pack_files import pack_file

from spells import parse_spell_row

# Checks that both combat profiles survive parsing for every authored spell.
pytestmark = pytest.mark.pack_acceptance

CONTENT = pack_file("spells.json")


def test_authored_combat_profiles_survive_load():
    rows = json.loads(CONTENT.read_text())
    assert rows
    for row in rows:
        spell = parse_spell_row(row["id"], row)
        assert spell.save_condition == row.get("save_condition")
        assert spell.combat_damage == row.get("combat_damage")
