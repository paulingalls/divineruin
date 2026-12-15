"""A shared id silently routes to the first namespace and makes the other capability unreachable."""

import json
from itertools import combinations

import pytest
from pack_files import pack_file

from _gods_content import load_gods
from activate_tools import _RESERVED
from veil_ward import VEIL_ANCHORS

pytestmark = pytest.mark.pack_acceptance

_CONTENT = pack_file("")


def _ids(filename: str) -> set[str]:
    rows = json.loads((_CONTENT / filename).read_text())
    return {row["id"] for row in rows}


def test_activate_routed_namespaces_are_pairwise_disjoint():
    tier_ids = [a["id"] for p in load_gods() for a in p["layer_3_tier_abilities"].values()]
    assert len(tier_ids) == len(set(tier_ids))
    namespaces = {
        "patron_abilities": set(tier_ids),
        "reserved": set(_RESERVED),
        "anchors": set(VEIL_ANCHORS),
        "spells": _ids("spells.json"),
        "abilities": _ids("archetype_abilities.json"),
        "variants": _ids("mentor_variants.json"),
    }
    for (left_name, left_ids), (right_name, right_ids) in combinations(namespaces.items(), 2):
        collisions = left_ids & right_ids
        assert not collisions, (
            f"activate() namespace collision between {left_name} and {right_name}; "
            f"the earlier route shadows the later one: {sorted(collisions)}"
        )
