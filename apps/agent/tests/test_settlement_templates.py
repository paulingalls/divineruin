import json
import re

import pytest
from pack_files import pack_file
from settlement_templates_config_fixture import load_fixture_config

import settlement_templates
from settlement_templates import (
    get_settlement_name_pool,
    get_settlement_personality,
    get_settlement_tier,
    is_loaded,
    parse_settlement_template_row,
    set_settlement_templates,
)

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

_TIER_IDS = {"hamlet", "village", "town", "city"}
_PERSONALITY_IDS = {
    "prosperous",
    "struggling",
    "military",
    "scholarly",
    "corrupt",
    "devout",
    "frontier",
    "refuge",
}


def _row(rid: str) -> dict:
    return next(e for e in _RAW if e["id"] == rid)


class TestCardinality:
    def test_four_tiers_eight_personalities_and_one_name_pool(self):
        tiers = {e["id"] for e in _RAW if e["kind"] == "tier"}
        personalities = {e["id"] for e in _RAW if e["kind"] == "personality"}
        name_pools = {e["id"] for e in _RAW if e["kind"] == "name_pool"}
        assert tiers == _TIER_IDS
        assert personalities == _PERSONALITY_IDS
        assert name_pools == {"default_names"}
        assert len(_RAW) == 13

    def test_ids_unique(self):
        ids = [e["id"] for e in _RAW]
        assert len(ids) == len(set(ids))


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

    def test_tier_max_below_min_fails_loud(self):
        bad = {**_row("village"), "role_counts": {"guard": {"min": 4, "max": 2}}}
        with pytest.raises(ValueError, match="village"):
            parse_settlement_template_row("village", bad)

    def test_inventory_modifier_pins(self):
        assert parse_settlement_template_row("prosperous", _row("prosperous"))["inventory_modifier"] > 1.0
        assert parse_settlement_template_row("struggling", _row("struggling"))["inventory_modifier"] < 1.0
        assert parse_settlement_template_row("military", _row("military"))["inventory_modifier"] == 1.0


class TestAccessors:
    def test_get_returns_loaded(self):
        set_settlement_templates(*load_fixture_config())
        assert is_loaded()
        assert get_settlement_tier("city")["kind"] == "tier"
        assert get_settlement_personality("corrupt")["kind"] == "personality"
        assert get_settlement_name_pool("default_names")["kind"] == "name_pool"

    def test_unknown_tier_fails_loud(self):
        set_settlement_templates(*load_fixture_config())
        with pytest.raises(ValueError, match="keldaran_hold"):
            get_settlement_tier("keldaran_hold")

    def test_unknown_personality_fails_loud(self):
        set_settlement_templates(*load_fixture_config())
        with pytest.raises(ValueError, match="bogus"):
            get_settlement_personality("bogus")

    def test_unknown_name_pool_fails_loud(self):
        set_settlement_templates(*load_fixture_config())
        with pytest.raises(ValueError, match="bogus"):
            get_settlement_name_pool("bogus")

    def test_set_seam_isolates_catalog(self):
        tiers, personalities, name_pools = load_fixture_config()
        set_settlement_templates({"city": tiers["city"]}, {"corrupt": personalities["corrupt"]}, name_pools)
        assert is_loaded()
        assert get_settlement_tier("city")["id"] == "city"
        with pytest.raises(ValueError):
            get_settlement_tier("village")
        set_settlement_templates(*load_fixture_config())

    def test_catalog_without_name_pool_is_not_loaded(self):
        tiers, personalities, _ = load_fixture_config()
        set_settlement_templates(tiers, personalities, {})
        assert not is_loaded()
        set_settlement_templates(*load_fixture_config())

    def test_module_globals_present(self):
        assert hasattr(settlement_templates, "load_settlement_templates")
