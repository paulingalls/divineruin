import json
import re

import pytest
from pack_files import pack_file

from settlement_templates import (
    parse_settlement_template_row,
)

# Certifies authored name collisions, role links and personality modifiers.
pytestmark = pytest.mark.pack_acceptance

_CONTENT_PATH = pack_file("settlement_templates.json")

_RAW = json.loads(_CONTENT_PATH.read_text())

_ARCHETYPE_PATH = pack_file("role_archetypes.json")

_ARCHETYPE_IDS = {e["id"] for e in json.loads(_ARCHETYPE_PATH.read_text())}

_CONTENT_DIR = _CONTENT_PATH.parent

# Every word of every authored character name the DM voices. A generated roster name that
# collides with one of these makes the DM say a stranger's line in a known character's name.
_AUTHORED_NAME_FILES = ("voice_registry.json", "npcs.json", "companions.json", "gods.json")

_ROLE_KEYS = {entry["voice_id"] for entry in json.loads(_ARCHETYPE_PATH.read_text())}

_AUTHORED_NAME_WORDS = {
    word.lower()
    for f in _AUTHORED_NAME_FILES
    for entry in json.loads((_CONTENT_DIR / f).read_text())
    if entry.get("character_id") not in _ROLE_KEYS
    for word in re.findall(r"[A-Za-z']+", entry["name"])
}


def _row(rid: str) -> dict:
    return next(e for e in _RAW if e["id"] == rid)


class TestParse:
    def test_name_pool_never_collides_with_an_authored_character(self):
        pool = _row("default_names")
        for generated in (*pool["names"], *pool["surnames"]):
            assert generated.lower() not in _AUTHORED_NAME_WORDS, (
                f"generated name {generated!r} collides with an authored character"
            )

    def test_tier_role_count_keys_reference_real_archetypes(self):
        for e in (r for r in _RAW if r["kind"] == "tier"):
            for role_id in e["role_counts"]:
                assert role_id in _ARCHETYPE_IDS, f"tier {e['id']} role_counts references unknown archetype {role_id!r}"

    def test_personality_modifier_keys_reference_real_archetypes(self):
        for e in (r for r in _RAW if r["kind"] == "personality"):
            for field in ("role_frequency_modifiers", "disposition_modifiers"):
                for role_id in e[field]:
                    assert role_id in _ARCHETYPE_IDS, (
                        f"personality {e['id']}.{field} references unknown archetype {role_id!r}"
                    )

    def test_corrupt_pins(self):
        corrupt = parse_settlement_template_row("corrupt", _row("corrupt"))
        assert corrupt["role_frequency_modifiers"]["fence"] >= 1
        assert corrupt["role_frequency_modifiers"]["merchant_black_market"] >= 1
        assert corrupt["disposition_modifiers"]["guard"] == -1

    def test_inventory_modifier_pins(self):
        assert parse_settlement_template_row("prosperous", _row("prosperous"))["inventory_modifier"] > 1.0
        assert parse_settlement_template_row("struggling", _row("struggling"))["inventory_modifier"] < 1.0
        assert parse_settlement_template_row("military", _row("military"))["inventory_modifier"] == 1.0
