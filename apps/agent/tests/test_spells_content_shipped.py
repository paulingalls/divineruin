import json

import pytest
from pack_files import pack_file

from spells import parse_spell_row

# Certifies concentration duration and source resonance across authored spells.
pytestmark = pytest.mark.pack_acceptance

CONTENT_PATH = pack_file("spells.json")

_RAW = json.loads(CONTENT_PATH.read_text())


def test_authored_concentration_durations_survive_load():
    assert _RAW
    for row in _RAW:
        spell = parse_spell_row(row["id"], row)
        assert spell.concentration_duration_seconds == row.get("concentration_duration_seconds")


@pytest.mark.parametrize("row", _RAW, ids=[r["id"] for r in _RAW])
def test_resonance_is_keyed_by_the_rows_own_source(row):
    assert row["source"] in row["resonance_by_source"]
