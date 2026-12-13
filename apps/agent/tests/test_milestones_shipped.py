import json

import pytest
from archetypes_config_fixture import load_archetype_rows
from pack_files import pack_file

from milestones import (
    get_archetype_milestones,
    parse_milestone_row,
    set_milestones,
)

pytestmark = pytest.mark.shipped_pack_pending

CONTENT_PATH = pack_file("archetype_milestones.json")

ARCHETYPE_IDS = {row["id"] for row in load_archetype_rows()}


def _seed_from_content() -> None:
    raw = json.loads(CONTENT_PATH.read_text())
    set_milestones({row["id"]: parse_milestone_row(row["id"], row) for row in raw})


def test_get_archetype_milestones_resolves_authored_archetypes():
    _seed_from_content()
    for aid in ARCHETYPE_IDS:
        ms = get_archetype_milestones(aid)
        assert sorted(m.level for m in ms) == [5, 10, 15, 20], f"{aid} missing a tier"
