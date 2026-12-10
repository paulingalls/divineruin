"""Noncanonical personality tags would silently bypass resistance."""

import pytest
from npcs_config_fixture import load_fixture_config

from aethos_clock import world_clock
from npcs import parse_npc_row
from role_archetypes import DISPOSITIONS
from social_resolution import RESISTANCE_TAGS

pytestmark = pytest.mark.shipped_pack_pending


def _base_npc(**overrides) -> dict:
    """A minimal valid NPC row; override single fields per test."""
    npc = {
        "id": "npc_fixture",
        "name": "Test NPC",
        "role": "tester",
        "role_archetype": "scholar_sage",
        "speech_style": "plain",
        "voice_id": "TEST_VOICE",
        "faction": "none",
        "personality": ["pragmatic"],
        "knowledge": {"free": [], "disposition >= friendly": []},
        "schedule": {},
        "default_disposition": "neutral",
    }
    npc.update(overrides)
    return npc


class TestResistanceTagParsing:
    def test_canonical_tags_accepted(self):
        parse_npc_row(
            "npc_ok", _base_npc(resistance_tags=["pragmatic", "greedy"]), day_start_hour=world_clock().day_start_hour
        )

    def test_absent_resistance_tags_ok(self):
        parse_npc_row("npc_bare", _base_npc(), day_start_hour=world_clock().day_start_hour)

    def test_empty_resistance_tags_ok(self):
        parse_npc_row("npc_empty", _base_npc(resistance_tags=[]), day_start_hour=world_clock().day_start_hour)

    def test_unknown_tag_fails_loud(self):
        with pytest.raises(ValueError, match="bogus"):
            parse_npc_row(
                "npc_bad",
                _base_npc(resistance_tags=["pragmatic", "bogus"]),
                day_start_hour=world_clock().day_start_hour,
            )

    def test_non_list_resistance_tags_fails_loud(self):
        with pytest.raises(ValueError):
            parse_npc_row(
                "npc_str", _base_npc(resistance_tags="pragmatic"), day_start_hour=world_clock().day_start_hour
            )


class TestNpcCatalogResistanceTags:
    def test_real_catalog_loads_and_tags_are_canonical(self):
        catalog = load_fixture_config()
        for npc_id, npc in catalog.items():
            assert "resistance_tags" in npc, f"{npc_id} missing resistance_tags"
            tags = npc["resistance_tags"]
            assert isinstance(tags, list), f"{npc_id} resistance_tags not a list"
            for tag in tags:
                assert tag in RESISTANCE_TAGS, f"{npc_id} has non-canonical tag {tag!r}"
            assert npc["default_disposition"] in DISPOSITIONS

    def test_catalog_exercises_the_full_resistance_surface(self):
        seen = {tag for npc in load_fixture_config().values() for tag in npc.get("resistance_tags", [])}
        assert seen == set(RESISTANCE_TAGS), f"uncovered tags: {set(RESISTANCE_TAGS) - seen}"
