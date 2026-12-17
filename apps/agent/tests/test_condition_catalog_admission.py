import json

import pytest
from pack_files import pack_file

from _gods_content import archetype_ids, engine_implementations, install_gods, load_gods, parse_engine_implementations
from condition_catalog import CONDITION_CATALOG
from creation_deities import DEITIES
from god_whisper_data import GOD_WHISPER_PROFILES
from world_schema import schema_enum


def test_installed_condition_specs_match_schema_names() -> None:
    assert set(CONDITION_CATALOG) == set(schema_enum("vocabulary.schema.json", "$defs", "condition_name"))


def test_condition_mismatch_refuses_before_publishing_patron_catalogs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(CONDITION_CATALOG, "unimplemented_condition", CONDITION_CATALOG["prone"])
    iron_resolve = CONDITION_CATALOG["iron_resolve"]
    deities = DEITIES.copy()
    profiles = GOD_WHISPER_PROFILES.copy()
    installed_gods = load_gods()
    installed_roster = archetype_ids()
    installed_registry = engine_implementations()
    gods = json.loads(pack_file("gods.json").read_text())
    kaelen = next(row for row in gods if row["god_id"] == "kaelen")
    kaelen["short_name"] += " Reloaded"
    kaelen["layer_1_gift"]["mechanics"]["amount"] += 1
    roster = frozenset(row["id"] for row in json.loads(pack_file("archetypes.json").read_text()))
    registry = parse_engine_implementations(json.loads(pack_file("engine_implementations.json").read_text()))

    with pytest.raises(ValueError) as refusal:
        install_gods(gods, roster, registry)

    assert str(refusal.value) == "condition_name table mismatch: missing=[], extra=['unimplemented_condition']"
    assert CONDITION_CATALOG["iron_resolve"] is iron_resolve
    assert deities == DEITIES
    assert profiles == GOD_WHISPER_PROFILES
    assert load_gods() is installed_gods
    assert archetype_ids() is installed_roster
    assert engine_implementations() is installed_registry
