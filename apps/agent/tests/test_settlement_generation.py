"""Exercise settlement rules with loaded fixture roles and templates."""

import json
import random

import pytest
from pack_files import pack_file
from settlement_templates_config_fixture import load_fixture_config

from role_archetypes import (
    create_npc_from_archetype,
    get_role_archetype,
    parse_role_archetype_row,
    set_role_archetypes,
)
from settlement_generation import (
    _effective_ranges,
    generate_settlement_npcs,
    generate_settlement_roster,
    instantiate_npc_from_template,
)
from settlement_templates import (
    get_settlement_name_pool,
    set_settlement_templates,
)
from voices import VOICES


@pytest.fixture(autouse=True)
def _seed_catalogs():
    """Seed both content catalogs from the real JSON before each test."""
    set_settlement_templates(*load_fixture_config())
    set_role_archetypes({e["id"]: parse_role_archetype_row(e["id"], e) for e in _ARCHETYPES})


_CONTENT = pack_file("")

_ARCHETYPES = json.loads((_CONTENT / "role_archetypes.json").read_text())


class TestGenerate:
    def test_counts_within_effective_ranges_and_roles_valid(self):
        counts = generate_settlement_npcs("village", "frontier", rng=random.Random(0))
        ranges = _effective_ranges("village", "frontier")
        assert set(counts) == set(ranges)
        for role_id, n in counts.items():
            assert ranges[role_id]["min"] <= n <= ranges[role_id]["max"]

    def test_hamlet_is_austere(self):
        counts = generate_settlement_npcs("hamlet", "scholarly", rng=random.Random(1))
        assert "fence" not in counts
        assert all(n <= 3 for n in counts.values())

    def test_seeded_rng_is_deterministic(self):
        a = generate_settlement_npcs("city", "prosperous", rng=random.Random(7))
        b = generate_settlement_npcs("city", "prosperous", rng=random.Random(7))
        assert a == b

    def test_keldaran_hold_maps_to_city(self):
        assert _effective_ranges("keldaran_hold", "frontier") == _effective_ranges("city", "frontier")

    def test_unknown_tier_and_personality_fail_loud(self):
        with pytest.raises(ValueError):
            generate_settlement_npcs("metropolis", "frontier", rng=random.Random(0))
        with pytest.raises(ValueError):
            generate_settlement_npcs("city", "bogus", rng=random.Random(0))


class TestRoster:
    def test_every_npc_has_unique_name_and_role_constrained_personality(self):
        population = {"fixture_watchkeeper": 4, "fixture_quay_vendor": 2}
        roster = generate_settlement_roster(population, rng=random.Random(11))
        assert len(roster) == sum(population.values())
        assert len({npc["name"] for npc in roster}) == len(roster)
        for npc in roster:
            assert set(npc) == {"role", "name", "personality", "voice_id"}
            traits = get_role_archetype(npc["role"]).personality_traits
            assert 2 <= len(npc["personality"]) <= 3
            assert set(npc["personality"]) <= set(traits)

    def test_roster_entries_carry_their_role_voice_tag(self):
        # AC1's subject: the tag the DM reads off the settlement_population payload. A key
        # that is not registered in VOICES resolves silently to the narrator.
        roster = generate_settlement_roster({"fixture_watchkeeper": 3, "fixture_quay_vendor": 2}, rng=random.Random(7))
        for entry in roster:
            assert entry["voice_id"] == get_role_archetype(entry["role"]).voice_id
            assert entry["voice_id"] in VOICES
        assert len({e["voice_id"] for e in roster}) == 2

    def test_fixed_seed_is_deterministic(self):
        population = {"fixture_watchkeeper": 3, "fixture_quay_vendor": 2}
        first = generate_settlement_roster(population, rng=random.Random(19))
        second = generate_settlement_roster(population, rng=random.Random(19))
        assert first == second

    def test_exhausted_name_pool_yields_speakable_unique_names(self):
        pool = get_settlement_name_pool()
        count = len(pool["names"]) + 4
        roster = generate_settlement_roster({"fixture_watchkeeper": count}, rng=random.Random(2))
        names = [npc["name"] for npc in roster]
        assert len(names) == len(set(names)) == count
        overflow = [n for n in names if n not in pool["names"]]
        assert len(overflow) == 4
        # Overflow is given+surname, never a numbered person ("Alden 2") the DM must say aloud.
        for name in overflow:
            given, _, surname = name.partition(" ")
            assert given in pool["names"] and surname in pool["surnames"], name

    def test_names_stay_unique_past_the_given_x_surname_catalog(self):
        # A population beyond the name combinations exercises the numeric-suffix fallback.
        pool = get_settlement_name_pool()
        catalog = len(pool["names"]) * (1 + len(pool["surnames"]))
        population = {"fixture_watchkeeper": catalog + 1}
        assert sum(population.values()) > catalog
        roster = generate_settlement_roster(population, rng=random.Random(7))
        names = [npc["name"] for npc in roster]
        assert len(set(names)) == len(names) == sum(population.values())

    def test_surnames_are_spread_across_the_pool_not_blocked_by_surname(self):
        # Draw fewer pairs than there are given names, so surname-major order would use only one surname.
        pool = get_settlement_name_pool()
        roster = generate_settlement_roster({"fixture_watchkeeper": 8, "fixture_quay_vendor": 5}, rng=random.Random(3))
        surnames = {npc["name"].partition(" ")[2] for npc in roster if " " in npc["name"]}
        assert len(surnames) >= len(pool["surnames"]) // 2

    def test_unknown_role_and_impossible_trait_count_fail_loud(self):
        with pytest.raises(ValueError, match="unknown"):
            generate_settlement_roster({"unknown": 1}, rng=random.Random(0))
        with pytest.raises(ValueError, match="fixture_watchkeeper"):
            generate_settlement_roster({"fixture_watchkeeper": 85}, rng=random.Random(0))

    @pytest.mark.parametrize("count", [-1, 1.5, True])
    def test_invalid_population_count_fails_loud(self, count):
        with pytest.raises(ValueError, match="fixture_watchkeeper"):
            generate_settlement_roster({"fixture_watchkeeper": count}, rng=random.Random(0))


class TestEffectiveRanges:
    def test_frequency_modifier_raises_present_role(self):
        r = _effective_ranges("town", "frontier")
        assert r["fixture_watchkeeper"] == {"min": 2, "max": 3}

    def test_positive_modifier_introduces_absent_role(self):
        r = _effective_ranges("hamlet", "fixture_stormbound")
        assert "fixture_watchkeeper" not in _effective_ranges("hamlet", "scholarly")
        assert r["fixture_watchkeeper"] == {"min": 0, "max": 1}

    def test_negative_modifier_floors_min_at_zero(self):
        r = _effective_ranges("village", "fixture_stormbound")
        assert r["fixture_smith"] == {"min": 0, "max": 0}

    def test_negative_modifier_on_absent_role_is_noop(self):
        r = _effective_ranges("village", "fixture_stormbound")
        assert all(rng["max"] >= 0 and rng["min"] >= 0 for rng in r.values())
        assert "merchant_traveling" not in r


class TestInstantiate:
    def test_calls_create_npc_and_preserves_base_keys(self):
        npc = instantiate_npc_from_template("fixture_quay_vendor", "village", "frontier")
        base = create_npc_from_archetype("fixture_quay_vendor")
        assert npc["role_archetype"] == base["role_archetype"]
        assert npc["services"] == base["services"]
        assert npc["knowledge_domains"] == base["knowledge_domains"]

    def test_overrides_pass_through(self):
        npc = instantiate_npc_from_template("fixture_watchkeeper", "town", "frontier", {"id": "npc_42", "name": "Bran"})
        assert npc["id"] == "npc_42"
        assert npc["name"] == "Bran"

    def test_disposition_modifier_lowers_watchkeeper_disposition(self):
        npc = instantiate_npc_from_template("fixture_watchkeeper", "city", "fixture_stormbound")
        assert npc["default_disposition"] == "unfriendly"

    def test_no_disposition_modifier_leaves_baseline(self):
        base = create_npc_from_archetype("fixture_watchkeeper")
        npc = instantiate_npc_from_template("fixture_watchkeeper", "city", "frontier")
        assert npc["default_disposition"] == base["default_disposition"]

    def test_price_modifier_composes_multiplicatively(self):
        base = create_npc_from_archetype("fixture_quay_vendor")
        prosperous = instantiate_npc_from_template("fixture_quay_vendor", "city", "prosperous")
        struggling = instantiate_npc_from_template("fixture_quay_vendor", "city", "struggling")
        assert prosperous["price_modifier"] == pytest.approx(base["price_modifier"] * 1.15)
        assert struggling["price_modifier"] == pytest.approx(base["price_modifier"] * 0.9)

    def test_inventory_richness_set_from_personality(self):
        prosperous = instantiate_npc_from_template("fixture_quay_vendor", "city", "prosperous")
        struggling = instantiate_npc_from_template("fixture_quay_vendor", "city", "struggling")
        assert prosperous["inventory_richness"] == 1.2
        assert struggling["inventory_richness"] == 0.8

    def test_keldaran_hold_tier_validates(self):
        instantiate_npc_from_template("fixture_watchkeeper", "keldaran_hold", "frontier")
        with pytest.raises(ValueError):
            instantiate_npc_from_template("fixture_watchkeeper", "metropolis", "frontier")

    def test_override_wins_over_personality_modifiers(self):
        npc = instantiate_npc_from_template(
            "fixture_watchkeeper",
            "city",
            "fixture_stormbound",
            {"default_disposition": "trusted", "inventory_richness": 5.0},
        )
        assert npc["default_disposition"] == "trusted"  # not shifted
        assert npc["inventory_richness"] == 5.0  # not overwritten from personality

    def test_override_price_modifier_skips_multiply(self):
        npc = instantiate_npc_from_template("fixture_quay_vendor", "city", "prosperous", {"price_modifier": 3.0})
        assert npc["price_modifier"] == 3.0  # not multiplied by 1.15

    def test_off_ladder_override_disposition_fails_loud(self):
        with pytest.raises(ValueError, match="not in"):
            instantiate_npc_from_template("fixture_watchkeeper", "city", "frontier", {"default_disposition": "weird"})
