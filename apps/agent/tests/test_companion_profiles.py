"""The loader tests isolate parsing and scaling; stored loading needs real Postgres."""

import copy
import json

import pytest
from pack_files import pack_file

import companion_profiles
from companion_profiles import (
    Companion,
    get_companion_profile,
    is_loaded,
    load_companion_profiles,
    parse_companion_row,
    select_companion_for_archetype,
    set_companion_profiles,
)
from companion_scaling import (
    companion_attacks_to_action_pool,
    scale_companion_stats_to_player_level,
)
from hp_scaling import calculate_max_hp

_CONTENT_PATH = pack_file("companions.json")
_RAW = json.loads(_CONTENT_PATH.read_text())

_IDS = {row["id"] for row in _RAW}


def _row(rid: str) -> dict:
    return next(e for e in _RAW if e["id"] == rid)


class TestParse:
    def test_missing_errand_injury_reduction_rejects(self):
        row = {k: v for k, v in _row("fixture_kite").items() if k != "errand_injury_reduction"}
        with pytest.raises(ValueError):
            parse_companion_row("fixture_kite", row)

    def test_missing_gender_rejects(self):
        row = {k: v for k, v in _row("fixture_kite").items() if k != "gender"}
        with pytest.raises(ValueError):
            parse_companion_row("fixture_kite", row)

    def test_bad_disposition_raises(self):
        bad = copy.deepcopy(_row("fixture_rook"))
        bad["default_disposition"] = "smitten"
        with pytest.raises(ValueError, match="default_disposition"):
            parse_companion_row("fixture_rook", bad)

    def test_bad_tactical_preference_raises(self):
        bad = copy.deepcopy(_row("fixture_rook"))
        bad["tactical_preference"] = "berserk"
        with pytest.raises(ValueError, match="tactical_preference"):
            parse_companion_row("fixture_rook", bad)

    def test_wrong_save_count_raises(self):
        bad = copy.deepcopy(_row("fixture_rook"))
        bad["save_proficiencies"] = ["strength"]
        with pytest.raises(ValueError, match="/save_proficiencies"):
            parse_companion_row("fixture_rook", bad)

    def test_bad_attribute_scaling_target_raises(self):
        bad = copy.deepcopy(_row("fixture_rook"))
        bad["scaling_rules"]["attribute_scaling"][0]["attribute"] = "luck"
        with pytest.raises(ValueError, match="attribute"):
            parse_companion_row("fixture_rook", bad)

    def test_missing_field_raises_with_row_id(self):
        bad = copy.deepcopy(_row("fixture_rook"))
        del bad["base_attributes"]
        with pytest.raises(ValueError, match="fixture_rook"):
            parse_companion_row("fixture_rook", bad)


class TestAccessor:
    def test_get_returns_each_companion(self):
        for cid in _IDS:
            assert get_companion_profile(cid).id == cid

    def test_is_loaded(self):
        assert is_loaded() is True

    def test_unknown_raises(self):
        with pytest.raises(ValueError, match="Unknown companion"):
            get_companion_profile("companion_nobody")


class TestScaling:
    ARCHETYPE = "warrior"
    CON_MOD = 2
    LEVELS = (1, 5, 10, 15, 20)

    def test_hp_is_fraction_of_player_max_hp(self):
        from math import floor

        for cid in _IDS:
            comp = get_companion_profile(cid)
            factor = comp.scaling_rules.hp_factor
            for level in self.LEVELS:
                player_hp = calculate_max_hp(self.ARCHETYPE, level, self.CON_MOD)
                scaled = scale_companion_stats_to_player_level(comp, player_hp, level)
                assert scaled.hp == floor(player_hp * factor), f"{cid} L{level}"

    def test_scaling_does_not_mutate_base_attributes(self):
        rook = get_companion_profile("fixture_rook")
        before = dict(rook.base_attributes)
        scale_companion_stats_to_player_level(rook, 100, 20)
        assert rook.base_attributes == before


class TestActionPool:
    def test_malformed_damage_without_dice_term_raises(self):
        broken = copy.deepcopy(_row("fixture_rook"))
        broken["attacks"][0]["damage"] = "STR"
        bad_profile = parse_companion_row("fixture_rook", broken)
        with pytest.raises(ValueError, match="damage"):
            companion_attacks_to_action_pool(bad_profile)

    def test_malformed_hit_without_attribute_raises(self):
        broken = copy.deepcopy(_row("fixture_rook"))
        broken["attacks"][0]["hit"] = "prof"
        bad_profile = parse_companion_row("fixture_rook", broken)
        with pytest.raises(ValueError, match="hit"):
            companion_attacks_to_action_pool(bad_profile)


class TestLoader:
    async def test_load_does_not_wipe_catalog_on_bad_row(self, monkeypatch):
        import db

        class _BadPool:
            async def fetch(self, _query):
                return [{"id": "companion_broken", "data": {"name": "Broken"}}]

        async def _fake_get_pool():
            return _BadPool()

        monkeypatch.setattr(db, "get_pool", _fake_get_pool)
        assert is_loaded()  # seeded by the autouse fixture
        with pytest.raises(ValueError, match="companion_broken"):
            await load_companion_profiles()
        assert get_companion_profile("fixture_rook").name == "Rook"

    async def test_load_populates_from_pool(self, monkeypatch):
        import db

        rows = [{"id": e["id"], "data": e} for e in _RAW]

        class _GoodPool:
            async def fetch(self, _query):
                return rows

        async def _fake_get_pool():
            return _GoodPool()

        set_companion_profiles({})
        assert not is_loaded()
        monkeypatch.setattr(db, "get_pool", _fake_get_pool)
        await load_companion_profiles()
        assert set(companion_profiles._companion_profiles) == {row["id"] for row in rows}


def _catalog_with(complements_by_id: dict[str, list[str]]) -> dict[str, Companion]:
    """Fixture catalog with the given companions' `complements` overridden."""
    return {
        e["id"]: parse_companion_row(e["id"], {**e, "complements": complements_by_id.get(e["id"], e["complements"])})
        for e in _RAW
    }


class TestSelectCompanionForArchetype:
    def test_zero_match_fails_loud(self):
        rook = [a for a in _row("fixture_rook")["complements"] if a != "mage"]
        set_companion_profiles(_catalog_with({"fixture_rook": rook}))
        with pytest.raises(ValueError, match="mage"):
            select_companion_for_archetype("mage")

    def test_multi_match_fails_loud(self):
        kite = [*_row("fixture_kite")["complements"], "mage"]
        set_companion_profiles(_catalog_with({"fixture_kite": kite}))
        with pytest.raises(ValueError, match="mage") as exc:
            select_companion_for_archetype("mage")
        assert "fixture_rook" in str(exc.value) and "fixture_kite" in str(exc.value)

    def test_unknown_archetype_fails_loud(self):
        with pytest.raises(ValueError, match="necromancer"):
            select_companion_for_archetype("necromancer")
