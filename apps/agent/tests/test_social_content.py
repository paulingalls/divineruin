"""Noncanonical personality tags would silently bypass resistance."""

import pytest

from aethos_clock import world_clock
from npcs import parse_npc_row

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
