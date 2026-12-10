import json

import pytest
from pack_files import pack_file

from spells import parse_spell_row

pytestmark = pytest.mark.shipped_pack_pending

CONTENT_PATH = pack_file("spells.json")

_RAW = json.loads(CONTENT_PATH.read_text())


@pytest.mark.parametrize("value", [None, True, -1, 0, 1.5])
def test_concentration_requires_positive_integer_duration(value: object) -> None:
    row = next(row for row in _RAW if row["id"] == "divine_bless")
    with pytest.raises(ValueError, match="concentration_duration_seconds"):
        parse_spell_row(row["id"], {**row, "concentration_duration_seconds": value})


def test_concentration_requires_duration() -> None:
    row = dict(next(row for row in _RAW if row["id"] == "divine_bless"))
    row.pop("concentration_duration_seconds", None)
    with pytest.raises(ValueError, match="concentration_duration_seconds"):
        parse_spell_row(row["id"], row)


def test_authored_concentration_durations_survive_load():
    assert _RAW
    for row in _RAW:
        spell = parse_spell_row(row["id"], row)
        assert spell.concentration_duration_seconds == row.get("concentration_duration_seconds")


@pytest.mark.parametrize("row", _RAW, ids=[r["id"] for r in _RAW])
def test_resonance_is_keyed_by_the_rows_own_source(row):
    assert row["source"] in row["resonance_by_source"]
