"""This elective catalog is source-keyed; core spells stay archetype abilities. Tier access belongs to the archetype, not a spell row."""

import json

import pytest
from pack_files import pack_file

from leveling import is_spell_tier_unlocked, min_level_for_tier
from spells import (
    get_spell,
    parse_spell_row,
    set_spells,
)

# Certifies all authored spell sources, tiers, core spells and reaction windows.
pytestmark = pytest.mark.pack_acceptance

CONTENT_PATH = pack_file("spells.json")

SPELL_SOURCES = {"arcane", "divine", "primal"}

SPELL_TIERS = {"cantrip", "minor", "standard", "major", "supreme"}

# Representative full-caster archetype per spell source. The 87 content spells are all
# full-caster-source (arcane/divine/primal), so each is gated by a full caster of its
# source; the per-archetype floors live in archetypes.json.
SOURCE_REPRESENTATIVE = {"arcane": "mage", "divine": "cleric", "primal": "druid"}


def _seed_from_content() -> None:
    raw = json.loads(CONTENT_PATH.read_text())
    set_spells({row["id"]: parse_spell_row(row["id"], row) for row in raw})


def test_content_every_row_parses_and_covers_each_source_and_tier():
    _seed_from_content()
    raw = json.loads(CONTENT_PATH.read_text())
    assert raw, "spells.json is empty"
    pairs = set()
    for row in raw:
        s = get_spell(row["id"])
        assert s.source in SPELL_SOURCES
        assert s.spell_tier in SPELL_TIERS
        pairs.add((s.source, s.spell_tier))
    for source in SPELL_SOURCES:
        for tier in SPELL_TIERS:
            assert (source, tier) in pairs, f"missing {source}/{tier} in spells.json"


def test_content_spell_tiers_are_gated_by_the_per_archetype_table():
    _seed_from_content()
    raw = json.loads(CONTENT_PATH.read_text())
    for row in raw:
        s = get_spell(row["id"])
        archetype = SOURCE_REPRESENTATIVE[s.source]
        floor = min_level_for_tier(archetype, s.spell_tier)
        assert floor is not None, f"{archetype} should reach {s.spell_tier} tier"
        assert is_spell_tier_unlocked(archetype, s.spell_tier, floor) is True
        if floor > 1:
            assert is_spell_tier_unlocked(archetype, s.spell_tier, floor - 1) is False


def test_content_includes_caster_core_spells():
    _seed_from_content()
    raw = json.loads(CONTENT_PATH.read_text())
    names = {row["name"].lower() for row in raw}
    for core in ("arcane bolt", "sacred flame", "heal wounds", "thorn whip", "healing touch"):
        assert core in names, f"M3.3 casting catalog must carry core spell {core!r}"


def test_content_reaction_windows():
    _seed_from_content()
    windows = {}
    for row in json.loads(CONTENT_PATH.read_text()):
        if window := getattr(get_spell(row["id"]), "reaction_window", None):
            windows[row["id"]] = window
    assert windows == {
        "arcane_shield_spell": "on_targeted",
        "primal_bark_skin": "on_hit",
        "divine_shield_of_faith": "on_ally_hit",
        "primal_natures_grasp": "on_enemy_move",
        "arcane_counterspell": "on_spell_cast",
    }
