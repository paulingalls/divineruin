"""This catalog holds activatables; passive milestone grants and specialization spells have separate owners."""

import json
import re

import pytest
from pack_files import pack_file

ABILITIES_JSON = pack_file("archetype_abilities.json")

ARCHETYPE_IDS = {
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

POOLS_L4_AND_L8 = {"warrior", "guardian", "skirmisher", "rogue", "spy", "diplomat", "marshal"}
POOLS_L4_ONLY = {"bard", "paladin"}

SPELLS_JSON = pack_file("spells.json")

ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def _is_spell_backed(row: dict) -> bool:
    return "spell_id" in row


@pytest.fixture(scope="module")
def rows() -> list[dict]:
    data = json.loads(ABILITIES_JSON.read_text())
    assert isinstance(data, list), "archetype_abilities.json must be a top-level array"
    by_id = {row["id"]: row for row in data}
    assert len(by_id) == len(data), "duplicate ability id in archetype_abilities.json"
    return data


def _by_archetype(rows: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {aid: [] for aid in ARCHETYPE_IDS}
    for row in rows:
        out.setdefault(row["archetype_id"], []).append(row)
    return out


def test_every_archetype_has_a_core_ability(rows):
    by_arch = _by_archetype(rows)
    for aid in ARCHETYPE_IDS:
        cores = [r for r in by_arch[aid] if r["ability_type"] == "core"]
        assert cores, f"{aid} has no core ability"


def test_elective_pool_sizes(rows):
    by_arch = _by_archetype(rows)
    for aid in POOLS_L4_AND_L8:
        l4 = [r for r in by_arch[aid] if r["ability_type"] == "elective" and r["level_requirement"] == 4]
        l8 = [r for r in by_arch[aid] if r["ability_type"] == "elective" and r["level_requirement"] == 8]
        assert len(l4) == 4, f"{aid} L4 elective pool has {len(l4)} options, expected 4"
        assert len(l8) == 4, f"{aid} L8 elective pool has {len(l8)} options, expected 4"
    for aid in POOLS_L4_ONLY:
        l4 = [r for r in by_arch[aid] if r["ability_type"] == "elective" and r["level_requirement"] == 4]
        l8 = [r for r in by_arch[aid] if r["ability_type"] == "elective" and r["level_requirement"] == 8]
        assert len(l4) == 4, f"{aid} L4 elective pool has {len(l4)} options, expected 4"
        assert len(l8) == 0, f"{aid} should have no L8 technique pool, found {len(l8)}"
    no_pool = ARCHETYPE_IDS - POOLS_L4_AND_L8 - POOLS_L4_ONLY
    for aid in no_pool:
        electives = [r for r in by_arch[aid] if r["ability_type"] == "elective"]
        assert not electives, (
            f"{aid} has no elective pool in M2.2 but found {len(electives)} elective row(s): "
            f"{[r['id'] for r in electives]}"
        )


def test_abilities_reference_known_archetypes(rows):
    for row in rows:
        assert row["archetype_id"] in ARCHETYPE_IDS, row["id"]


def test_spell_backed_rows_reference_a_real_catalog_spell(rows):
    spells_raw = json.loads(SPELLS_JSON.read_text())

    def _spell_ids(obj):
        if isinstance(obj, dict):
            if "spell_tier" in obj and "focus_cost" in obj:
                yield obj["id"]
            else:
                for v in obj.values():
                    yield from _spell_ids(v)
        elif isinstance(obj, list):
            for v in obj:
                yield from _spell_ids(v)

    catalog_ids = set(_spell_ids(spells_raw))
    for row in rows:
        if _is_spell_backed(row):
            assert row["spell_id"] in catalog_ids, (
                f"{row['id']} references spell_id {row['spell_id']!r} not in spells.json"
            )


def test_ids_unique_and_well_formed(rows):
    for row in rows:
        rid = row["id"]
        assert isinstance(rid, str) and ID_RE.match(rid), f"malformed ability id: {rid!r}"
