"""Expected HP numbers are independent of loaded chassis data so a catalog change cannot certify itself."""

import pytest
from sample_fixtures import GUILD_PLAYER, SAMPLE_PLAYER

from archetypes import get_archetype_chassis
from hp_scaling import calculate_hp, calculate_max_hp

pytestmark = pytest.mark.shipped_pack_pending


class TestSampleFixtureArchetypes:
    @pytest.mark.parametrize("player", [SAMPLE_PLAYER, GUILD_PLAYER], ids=["sample", "guild"])
    def test_class_is_a_known_archetype(self, player):
        assert get_archetype_chassis(player["class"]).id == player["class"]


class TestCalculateHP:
    def test_martial_l1_con1(self):
        assert calculate_hp(level=1, base_hp=12, growth=5, con_mod=1) == 13

    def test_martial_l10_con1(self):
        assert calculate_hp(level=10, base_hp=12, growth=5, con_mod=1) == 67

    def test_martial_l20_con1(self):
        assert calculate_hp(level=20, base_hp=12, growth=5, con_mod=1) == 127

    def test_primal_divine_l1_con1(self):
        assert calculate_hp(level=1, base_hp=10, growth=4, con_mod=1) == 11

    def test_primal_divine_l10_con1(self):
        assert calculate_hp(level=10, base_hp=10, growth=4, con_mod=1) == 56

    def test_primal_divine_l20_con1(self):
        assert calculate_hp(level=20, base_hp=10, growth=4, con_mod=1) == 106

    def test_arcane_shadow_l1_con1(self):
        assert calculate_hp(level=1, base_hp=8, growth=3, con_mod=1) == 9

    def test_arcane_shadow_l10_con1(self):
        assert calculate_hp(level=10, base_hp=8, growth=3, con_mod=1) == 45

    def test_arcane_shadow_l20_con1(self):
        assert calculate_hp(level=20, base_hp=8, growth=3, con_mod=1) == 85

    def test_martial_l1_con0(self):
        assert calculate_hp(level=1, base_hp=12, growth=5, con_mod=0) == 12

    def test_martial_l10_con0(self):
        assert calculate_hp(level=10, base_hp=12, growth=5, con_mod=0) == 57

    def test_martial_l20_con0(self):
        assert calculate_hp(level=20, base_hp=12, growth=5, con_mod=0) == 107

    def test_arcane_l1_con0(self):
        assert calculate_hp(level=1, base_hp=8, growth=3, con_mod=0) == 8

    def test_arcane_l20_con0(self):
        assert calculate_hp(level=20, base_hp=8, growth=3, con_mod=0) == 65

    def test_martial_l1_con5(self):
        assert calculate_hp(level=1, base_hp=12, growth=5, con_mod=5) == 17

    def test_martial_l10_con5(self):
        assert calculate_hp(level=10, base_hp=12, growth=5, con_mod=5) == 89

    def test_martial_l20_con5(self):
        assert calculate_hp(level=20, base_hp=12, growth=5, con_mod=5) == 169

    def test_negative_con_modifier(self):
        assert calculate_hp(level=1, base_hp=12, growth=5, con_mod=-1) == 11

    def test_negative_con_level10(self):
        assert calculate_hp(level=10, base_hp=12, growth=5, con_mod=-1) == 56

    def test_minimum_hp_floor(self):
        assert calculate_hp(level=1, base_hp=8, growth=3, con_mod=-20) >= 1

    def test_minimum_hp_floor_high_level(self):
        assert calculate_hp(level=5, base_hp=8, growth=3, con_mod=-20) >= 1


class TestCalculateMaxHP:
    def test_warrior_l1(self):
        assert calculate_max_hp("warrior", level=1, con_mod=1) == 13

    def test_mage_l10(self):
        assert calculate_max_hp("mage", level=10, con_mod=1) == 45

    def test_paladin_l20(self):
        assert calculate_max_hp("paladin", level=20, con_mod=1) == 106

    def test_unknown_archetype(self):
        with pytest.raises(ValueError, match="Unknown archetype"):
            calculate_max_hp("necromancer", level=1, con_mod=0)

    def test_warrior_level_progression_1_to_5(self):
        expected = {
            1: 13,  # 12 + 1
            2: 19,  # 12 + 1 + 1*(5 + 1) = 19
            3: 25,  # 12 + 1 + 2*(5 + 1) = 25
            4: 31,  # 12 + 1 + 3*(5 + 1) = 31
            5: 37,  # 12 + 1 + 4*(5 + 1) = 37
        }
        for level, hp in expected.items():
            assert calculate_max_hp("warrior", level=level, con_mod=1) == hp, f"warrior L{level} CON+1: expected {hp}"
