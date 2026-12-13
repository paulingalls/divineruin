"""Seed shipped catalogs rather than hand-built role/template models."""

import json
import math
import random

import pytest
from pack_files import pack_file
from test_settlement_generation import _seed_catalogs as _seed_catalogs

from role_archetypes import (
    DISPOSITIONS,
    get_role_archetype,
)
from settlement_generation import (
    _effective_ranges,
    generate_settlement_npcs,
    generate_settlement_roster,
    instantiate_npc_from_template,
)
from settlement_templates import (
    get_settlement_personality,
)

# Certifies authored roster capacity, corrupt modifiers and tier/personality combinations.
pytestmark = pytest.mark.pack_acceptance

_CONTENT = pack_file("")

_TEMPLATES = json.loads((_CONTENT / "settlement_templates.json").read_text())

_ARCHETYPES = json.loads((_CONTENT / "role_archetypes.json").read_text())

_ARCHETYPE_IDS = {e["id"] for e in _ARCHETYPES}

_TIER_IDS = [e["id"] for e in _TEMPLATES if e["kind"] == "tier"]

_PERSONALITY_IDS = [e["id"] for e in _TEMPLATES if e["kind"] == "personality"]


def _reachable_role_maxima() -> dict[str, int]:
    """Largest count each role can reach across every tier x personality the content ships."""
    maxima: dict[str, int] = {}
    for tier in _TIER_IDS:
        for personality in _PERSONALITY_IDS:
            for role, r in _effective_ranges(tier, personality).items():
                maxima[role] = max(maxima.get(role, 0), r["max"])
    return maxima


# Every SettlementSize (keldaran_hold has no tier row — generate normalizes it to city)
# crossed with every personality. The E2E sweep asserts no unknown role/disposition escapes.
_ALL_TIERS = [*_TIER_IDS, "keldaran_hold"]


class TestGenerate:
    def test_hamlet_is_austere(self):
        counts = generate_settlement_npcs("hamlet", "scholarly", rng=random.Random(1))
        assert "merchant_jeweler" not in counts
        assert all(n <= 3 for n in counts.values())


class TestRoster:
    def test_same_role_trait_sets_are_distinct_at_the_largest_reachable_count(self):
        # Derived from content, not a literal: a tier/personality bump must move this test,
        # not silently push a live settlement past its role's trait-set capacity.
        biggest = max(_reachable_role_maxima().items(), key=lambda kv: kv[1])
        roster = generate_settlement_roster({biggest[0]: biggest[1]}, rng=random.Random(5))
        trait_sets = [frozenset(npc["personality"]) for npc in roster]
        assert len(set(trait_sets)) == biggest[1]

    def test_every_reachable_role_count_fits_its_trait_pool(self):
        # generate_settlement_roster raises once a role's count exceeds C(n,2)+C(n,3) trait
        # sets, which would kill query_info(kind="settlement_population") for that settlement.
        for role, count in _reachable_role_maxima().items():
            n = len(get_role_archetype(role).personality_traits)
            capacity = math.comb(n, 2) + math.comb(n, 3)
            assert count <= capacity, f"{role} can reach {count} but has only {capacity} trait sets"


class TestCorruptAcceptance:
    def test_corrupt_raises_blackmarket_frequency_and_drops_guard_disposition(self):
        ranges = _effective_ranges("city", "corrupt")
        plain = _effective_ranges("city", "military")  # military has no fence/blackmarket freq mod
        assert ranges["fence"]["max"] > plain.get("fence", {"max": 0})["max"]
        assert ranges["merchant_black_market"]["max"] > plain["merchant_black_market"]["max"]
        guard = instantiate_npc_from_template("guard", "city", "corrupt")
        assert DISPOSITIONS.index(guard["default_disposition"]) < DISPOSITIONS.index("neutral")


class TestEndToEnd:
    @pytest.mark.parametrize("tier", _ALL_TIERS)
    @pytest.mark.parametrize("personality", _PERSONALITY_IDS)
    def test_every_tier_personality_yields_valid_roles_and_dispositions(self, tier, personality):
        counts = generate_settlement_npcs(tier, personality, rng=random.Random(123))
        ranges = _effective_ranges(tier, personality)
        assert counts, f"{tier}/{personality} generated an empty population"
        assert set(counts) == set(ranges), f"{tier}/{personality} role set drifted from spec ranges"
        for role_id, n in counts.items():
            assert role_id in _ARCHETYPE_IDS, f"{tier}/{personality} yielded unknown role {role_id!r}"
            lo, hi = ranges[role_id]["min"], ranges[role_id]["max"]
            assert lo <= n <= hi, f"{tier}/{personality} role {role_id!r} count {n} outside [{lo}, {hi}]"
            npc = instantiate_npc_from_template(role_id, tier, personality)
            assert npc["default_disposition"] in DISPOSITIONS
            assert npc["inventory_richness"] == get_settlement_personality(personality)["inventory_modifier"]
            assert isinstance(npc["price_modifier"], (int, float))
