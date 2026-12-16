import json

import pytest
from pack_files import pack_file

from companion_profiles import get_companion_profile, parse_companion_row, select_companion_for_archetype
from companion_scaling import companion_attacks_to_action_pool, scale_companion_stats_to_player_level

# Checks the shipped companion specifications and their archetype assignments.
pytestmark = pytest.mark.pack_acceptance

_RAW = json.loads(pack_file("companions.json").read_text())
_IDS = {row["id"] for row in _RAW}
_ARCHETYPE_IDS = sorted(row["id"] for row in json.loads(pack_file("archetypes.json").read_text()))
_EXPECTED = {archetype: row["id"] for row in _RAW for archetype in row["complements"]}


def _row(rid: str) -> dict:
    return next(entry for entry in _RAW if entry["id"] == rid)


class TestParse:
    def test_ability_bucket_cardinality(self):
        for e in _RAW:
            c = parse_companion_row(e["id"], e)
            assert 2 <= len(c.attacks) <= 4, f"{c.id} attacks"
            assert 2 <= len(c.passives) <= 3, f"{c.id} passives"
            assert 2 <= len(c.actives) <= 3, f"{c.id} actives"
            assert len(c.reactions) <= 1, f"{c.id} reactions"

    def test_every_row_declares_errand_injury_reduction(self):
        parsed = {e["id"]: parse_companion_row(e["id"], e) for e in _RAW}
        assert parsed["companion_kael"].errand_injury_reduction == 5
        assert {c.errand_injury_reduction for cid, c in parsed.items() if cid != "companion_kael"} == {0}

    def test_every_row_declares_a_known_gender(self):
        """Sable selection must not depend on gender."""
        for e in _RAW:
            c = parse_companion_row(e["id"], e)
            assert c.gender in {"male", "female", "nonbinary"}, f"{c.id}.gender {c.gender!r}"

    def test_sable_non_verbal(self):
        sable = parse_companion_row("companion_sable", _row("companion_sable"))
        assert sable.non_verbal is True
        assert not hasattr(sable, "sound_palette")
        assert sable.reactions == ()


class TestScaling:
    LEVELS = (1, 5, 10, 15, 20)

    def test_hp_factors_match_spec(self):
        assert get_companion_profile("companion_kael").scaling_rules.hp_factor == 0.75
        assert get_companion_profile("companion_lira").scaling_rules.hp_factor == 0.75
        assert get_companion_profile("companion_tam").scaling_rules.hp_factor == 0.75
        assert get_companion_profile("companion_sable").scaling_rules.hp_factor == 0.5

    def test_kael_ac_threshold_steps_at_l10(self):
        kael = get_companion_profile("companion_kael")
        assert scale_companion_stats_to_player_level(kael, 100, 1).ac == 15
        assert scale_companion_stats_to_player_level(kael, 100, 9).ac == 15
        assert scale_companion_stats_to_player_level(kael, 100, 10).ac == 17
        assert scale_companion_stats_to_player_level(kael, 100, 20).ac == 17

    def test_sable_flat_ac(self):
        sable = get_companion_profile("companion_sable")
        for level in self.LEVELS:
            assert scale_companion_stats_to_player_level(sable, 100, level).ac == 14

    def test_kael_strength_accumulates(self):
        kael = get_companion_profile("companion_kael")
        assert scale_companion_stats_to_player_level(kael, 100, 1).attributes["strength"] == 15
        assert scale_companion_stats_to_player_level(kael, 100, 4).attributes["strength"] == 16
        assert scale_companion_stats_to_player_level(kael, 100, 12).attributes["strength"] == 17


class TestActionPool:
    def test_kael_melee_attacks(self):
        kael = get_companion_profile("companion_kael")
        pool = companion_attacks_to_action_pool(kael)
        assert pool == [
            {
                "name": "Longsword",
                "damage": "1d8",
                "damage_type": "slashing",
                "properties": [],
                "governing_attribute": "strength",
            },
            {
                "name": "Shield Bash",
                "damage": "1d4",
                "damage_type": "bludgeoning",
                "properties": [],
                "governing_attribute": "strength",
            },
        ]

    def test_lira_ranged_attack_sets_ranged_flag(self):
        lira = get_companion_profile("companion_lira")
        pool = companion_attacks_to_action_pool(lira)
        assert pool == [
            {
                "name": "Arcane Bolt",
                "damage": "1d6",
                "damage_type": "force",
                "properties": [],
                "governing_attribute": "intelligence",
                "ranged": True,
            },
            {
                "name": "Radiant Mote",
                "damage": "1d4",
                "damage_type": "radiant",
                "properties": [],
                "governing_attribute": "intelligence",
                "ranged": True,
            },
        ]

    def test_tam_mixed_melee_and_ranged(self):
        tam = get_companion_profile("companion_tam")
        pool = companion_attacks_to_action_pool(tam)
        by_name = {a["name"]: a for a in pool}
        assert by_name["Short Sword"].get("ranged") is None  # melee -> no ranged key
        assert by_name["Shortbow"]["ranged"] is True
        assert by_name["Short Sword"]["damage"] == "1d6"  # +DEX stripped
        assert by_name["Short Sword"]["governing_attribute"] == "dexterity"
        assert by_name["Shortbow"]["governing_attribute"] == "dexterity"

    def test_every_companion_attack_yields_a_dice_term(self):
        for cid in _IDS:
            pool = companion_attacks_to_action_pool(get_companion_profile(cid))
            for action in pool:
                assert action["damage"], f"{cid} {action['name']} lost its dice term"


class TestSelectCompanionForArchetype:
    def test_complements_partition_the_archetypes(self):
        listed = [a for e in _RAW for a in e["complements"]]
        assert sorted(listed) == _ARCHETYPE_IDS
        assert len(listed) == len(set(listed))

    @pytest.mark.parametrize("archetype_id", _ARCHETYPE_IDS)
    def test_every_archetype_selects_its_one_companion(self, archetype_id):
        assert (
            select_companion_for_archetype(archetype_id, complements={row["id"]: row["complements"] for row in _RAW})
            == _EXPECTED[archetype_id]
        )
