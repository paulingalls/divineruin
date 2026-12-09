"""Milestones embed passive grants rather than referencing the activatable-ability catalog."""

import json
import re

import pytest
from pack_files import pack_file

from milestones import Grant, parse_milestone_row

MILESTONES_JSON = pack_file("archetype_milestones.json")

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


# L5 forks shaped by a patron choice — stubbed (empty options) pending Phase 8.
PATRON_DEFERRED = {"cleric", "paladin"}

EXTRA_ATTACK_L10 = {"warrior", "skirmisher", "paladin", "guardian"}


ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")


@pytest.fixture(scope="module")
def rows() -> list[dict]:
    data = json.loads(MILESTONES_JSON.read_text())
    assert isinstance(data, list), "archetype_milestones.json must be a top-level array"
    by_id = {row["id"]: row for row in data}
    assert len(by_id) == len(data), "duplicate milestone id in archetype_milestones.json"
    return data


def _by_archetype(rows: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {aid: [] for aid in ARCHETYPE_IDS}
    for row in rows:
        out.setdefault(row["archetype_id"], []).append(row)
    return out


def test_every_archetype_has_one_row_per_tier(rows):
    by_arch = _by_archetype(rows)
    for aid in ARCHETYPE_IDS:
        levels = sorted(r["level"] for r in by_arch[aid])
        assert levels == [5, 10, 15, 20], f"{aid} milestone levels {levels} != [5, 10, 15, 20]"
    assert len(rows) == len(ARCHETYPE_IDS) * 4, f"expected {len(ARCHETYPE_IDS) * 4} milestone rows, found {len(rows)}"


def test_patron_deferred_set_is_exactly_cleric_and_paladin(rows):
    deferred = {r["archetype_id"] for r in rows if r["patron_deferred"]}
    assert deferred == PATRON_DEFERRED, f"patron_deferred archetypes {sorted(deferred)} != {sorted(PATRON_DEFERRED)}"


def test_l10_extra_attack_flag(rows):
    loaded = {row["id"]: parse_milestone_row(row["id"], row) for row in rows}
    assert loaded["guardian_power"].grant == Grant(
        name="Extra Attack and Shield Mastery",
        effect="Make 2 attacks per round instead of 1. Shield AC +1; Intercept reduces incoming damage by 1d8 before it applies.",
        flag="extra_attack",
    )
    assert {
        row.archetype_id
        for row in loaded.values()
        if row.level == 10 and row.grant and row.grant.flag == "extra_attack"
    } == EXTRA_ATTACK_L10


def test_ids_unique_and_well_formed(rows):
    for row in rows:
        rid = row["id"]
        assert isinstance(rid, str) and ID_RE.match(rid), f"malformed milestone id: {rid!r}"
