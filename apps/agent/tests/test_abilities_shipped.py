import json

import pytest
from archetypes_config_fixture import load_archetype_rows
from pack_files import pack_file

from abilities import get_archetype_abilities, parse_ability_row, set_abilities

# Checks ability resolution for every authored archetype.
pytestmark = pytest.mark.pack_acceptance

ARCHETYPE_IDS = {row["id"] for row in load_archetype_rows()}


def _seed_from_content() -> None:
    rows = json.loads(pack_file("archetype_abilities.json").read_text())
    set_abilities({row["id"]: parse_ability_row(row["id"], row) for row in rows})


def test_get_archetype_abilities_resolves_authored_archetypes():
    _seed_from_content()
    for aid in ARCHETYPE_IDS:
        abilities = get_archetype_abilities(aid)
        assert abilities, f"{aid} resolves no abilities"
