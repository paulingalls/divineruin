"""Core spells are abilities and consume no elective slots; archetype tier access also subsumes hybrid caps."""

import json

import pytest
from pack_files import pack_file

import archetypes

# Certifies authored supreme-capped caster and magic-source membership.
pytestmark = pytest.mark.pack_acceptance

_ARCHETYPES_JSON = pack_file("archetypes.json")


def _archetypes_by_magic_source() -> dict[str | None, set[str]]:
    """Group archetype ids by magic_source from the content SSOT."""
    rows = json.loads(_ARCHETYPES_JSON.read_text())
    by_source: dict[str | None, set[str]] = {}
    for row in rows:
        by_source.setdefault(row.get("magic_source"), set()).add(row["id"])
    return by_source


def test_supreme_capped_archetypes_are_known_divine_casters():
    no_supreme = {
        a.id
        for a in archetypes._archetypes.values()
        if a.magic_source is not None and "supreme" not in a.spell_tier_min_levels
    }
    assert no_supreme == {"paladin", "diplomat", "marshal"}
    divine_in_content = _archetypes_by_magic_source().get("divine", set())
    assert divine_in_content >= no_supreme
    assert divine_in_content > no_supreme
