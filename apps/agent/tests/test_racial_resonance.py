"""Racial modifier rows are heterogeneous; callers forward each race-specific shape without coercion."""

import json

import pytest
from pack_files import pack_file

from racial_resonance import (
    get_racial_resonance_modifier,
    is_loaded,
    load_racial_resonance,
    parse_racial_resonance_row,
    set_racial_bonuses,
)

pytestmark = pytest.mark.shipped_pack_pending

CONTENT_PATH = pack_file("racial_resonance_bonuses.json")

RACE_ROWS = {row["id"]: row for row in json.loads(CONTENT_PATH.read_text())}
_HUMAN_ROW = RACE_ROWS["human"]
_DRAETHAR_ROW = RACE_ROWS["draethar"]


def test_parse_row_keeps_heterogeneous_value_types():
    r = parse_racial_resonance_row(_DRAETHAR_ROW["id"], _DRAETHAR_ROW)
    assert r.modifiers["inner_fire_resonance_reduction"] == 3
    assert r.modifiers["inner_fire_self_damage"] == "1d6"


def test_parse_row_fail_loud_names_the_row_on_missing_name():
    bad = {k: v for k, v in _HUMAN_ROW.items() if k != "name"}
    with pytest.raises(ValueError, match="human"):
        parse_racial_resonance_row("human", bad)


def test_parse_row_rejects_non_dict_modifiers():
    bad = {**_HUMAN_ROW, "modifiers": ["decay_bonus"]}
    with pytest.raises(ValueError, match="human"):
        parse_racial_resonance_row("human", bad)


def test_parse_row_rejects_missing_expected_modifier_key():
    bad = {**_DRAETHAR_ROW, "modifiers": {"inner_fire_resonance_reduction": 3}}  # missing the 1d6 key
    with pytest.raises(ValueError, match="draethar"):
        parse_racial_resonance_row("draethar", bad)


def test_parse_row_rejects_extra_modifier_key():
    bad = {**_HUMAN_ROW, "modifiers": {"decay_bonus": 1, "primal_reduction": 1}}
    with pytest.raises(ValueError, match="human"):
        parse_racial_resonance_row("human", bad)


def test_parse_row_rejects_wrong_value_type():
    bad = {**_HUMAN_ROW, "modifiers": {"decay_bonus": "two"}}
    with pytest.raises(ValueError, match="human"):
        parse_racial_resonance_row("human", bad)


@pytest.mark.parametrize("not_a_dict", [None, []])
def test_parse_row_rejects_non_dict_row(not_a_dict):
    with pytest.raises(ValueError, match="human"):
        parse_racial_resonance_row("human", not_a_dict)


def test_set_racial_bonuses_seam_replaces_state():
    set_racial_bonuses({"human": parse_racial_resonance_row(_HUMAN_ROW["id"], _HUMAN_ROW)})
    assert get_racial_resonance_modifier("human", "decay_bonus") == 1
    with pytest.raises(ValueError):
        get_racial_resonance_modifier("draethar", "inner_fire_self_damage")


def test_is_loaded_reflects_population():
    set_racial_bonuses({})
    assert is_loaded() is False
    set_racial_bonuses({"human": parse_racial_resonance_row(_HUMAN_ROW["id"], _HUMAN_ROW)})
    assert is_loaded() is True


class _FakePool:
    def __init__(self, rows):
        self._rows = rows

    async def fetch(self, _query):
        return self._rows


async def test_load_malformed_row_does_not_wipe_loaded_map(monkeypatch):
    set_racial_bonuses({"human": parse_racial_resonance_row(_HUMAN_ROW["id"], _HUMAN_ROW)})
    import db

    bad_rows = [
        {"id": _DRAETHAR_ROW["id"], "data": json.dumps(_DRAETHAR_ROW)},
        {"id": "orc", "data": json.dumps({"id": "orc", "name": "X", "modifiers": {"decay_bonus": 1}})},
    ]

    async def fake_get_pool():
        return _FakePool(bad_rows)

    monkeypatch.setattr(db, "get_pool", fake_get_pool)

    with pytest.raises(ValueError):
        await load_racial_resonance()

    assert get_racial_resonance_modifier("human", "decay_bonus") == 1
    with pytest.raises(ValueError):
        get_racial_resonance_modifier("draethar", "inner_fire_self_damage")


async def test_load_populates_from_pool(monkeypatch):
    set_racial_bonuses({})
    import db

    rows = [
        {"id": _HUMAN_ROW["id"], "data": json.dumps(_HUMAN_ROW)},
        {"id": _DRAETHAR_ROW["id"], "data": _DRAETHAR_ROW},  # dict (asyncpg may return parsed JSONB)
    ]

    async def fake_get_pool():
        return _FakePool(rows)

    monkeypatch.setattr(db, "get_pool", fake_get_pool)

    await load_racial_resonance()
    assert is_loaded() is True
    assert get_racial_resonance_modifier("human", "decay_bonus") == 1
    assert get_racial_resonance_modifier("draethar", "inner_fire_self_damage") == "1d6"
