"""Authored Kael profile checks."""

import json

import pytest
from pack_files import pack_file

pytestmark = pytest.mark.pack_acceptance  # Kael's authored profile lives in the shipped pack.


class TestKaelEntity:
    def test_kael_entity_valid_schema(self):
        companions_path = pack_file("companions.json")
        with open(companions_path) as f:
            companions = json.load(f)
        kael = next(c for c in companions if c["id"] == "companion_kael")

        assert kael["name"] == "Kael"
        assert kael["default_disposition"] == "friendly"
        assert kael["voice_id"] == "COMPANION_KAEL"

        knowledge = kael["knowledge"]
        assert "free" in knowledge
        assert "disposition >= friendly" in knowledge
        assert "disposition >= trusted" in knowledge
        assert len(knowledge["free"]) >= 2

        # Combat identity is the typed profile (scaling_rules + attacks), not an npcs combat_stats block.
        assert "scaling_rules" in kael
        assert len(kael["attacks"]) >= 2

        assert len(kael["personality"]) >= 3
        assert "speech_style" in kael
        assert len(kael["mannerisms"]) >= 2
