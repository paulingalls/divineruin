import json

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

pytestmark = pytest.mark.shipped_pack_pending

_CONTENT_PATH = pack_file("settlement_templates.json")

_RAW = json.loads(_CONTENT_PATH.read_text())

_ARCHETYPE_PATH = pack_file("role_archetypes.json")

_ARCHETYPE_IDS = {e["id"] for e in json.loads(_ARCHETYPE_PATH.read_text())}


def _row(rid: str) -> dict:
    return next(e for e in _RAW if e["id"] == rid)


class TestParse:
    def test_tier_max_below_min_fails_loud(self):
        bad = {**_row("village"), "role_counts": {"guard": {"min": 4, "max": 2}}}
        with pytest.raises(ValueError, match="village"):
            parse_settlement_template_row("village", bad)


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
