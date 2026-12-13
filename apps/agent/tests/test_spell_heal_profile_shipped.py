"""Heal profiles at the real catalog parsing boundary."""

import json

import pytest
from pack_files import pack_file

from spells import parse_spell_row

# Certifies all authored healing formulas and named spell exceptions.
pytestmark = pytest.mark.pack_acceptance

GOODBERRY = "primal_goodberry"


@pytest.fixture(scope="module")
def catalog():
    path = pack_file("spells.json")
    return {row["id"]: row for row in json.loads(path.read_text())}


def test_entire_healing_inventory_has_authored_formulas_or_an_explicit_exception(catalog):
    parsed = {id_: parse_spell_row(id_, row) for id_, row in catalog.items()}
    assert catalog
    for spell_id, row in catalog.items():
        assert parsed[spell_id].heal == row.get("heal")
    assert parsed["divine_prayer_of_healing"].max_targets == 6
    assert parsed[GOODBERRY].creates_item == {"item_id": "goodberry", "quantity": 5}
