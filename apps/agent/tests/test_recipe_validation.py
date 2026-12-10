import pytest
from pack_files import pack_file

import recipe_validation as rv

pytestmark = pytest.mark.shipped_pack_pending

SLOTS = {
    "untrained": {"max_recipe_tier": "basic", "known_recipe_slots": 3},
    "trained": {"max_recipe_tier": "trained", "known_recipe_slots": 8},
    "expert": {"max_recipe_tier": "expert", "known_recipe_slots": 15},
    "master": {"max_recipe_tier": "master", "known_recipe_slots": None},
}


class TestValidateRecipeSlotCapacity:
    def test_untrained_allows_basic_under_cap(self):
        result = rv.validate_recipe_slot_capacity("untrained", 2, "basic", SLOTS)
        assert result.allowed is True
        assert result.reason == ""

    def test_untrained_rejects_at_cap(self):
        result = rv.validate_recipe_slot_capacity("untrained", 3, "basic", SLOTS)
        assert result.allowed is False
        assert "3" in result.reason  # cap surfaced

    def test_untrained_rejects_recipe_tier_above_max(self):
        result = rv.validate_recipe_slot_capacity("untrained", 0, "trained", SLOTS)
        assert result.allowed is False
        assert "trained" in result.reason

    def test_trained_cap_is_eight(self):
        assert rv.validate_recipe_slot_capacity("trained", 7, "trained", SLOTS).allowed is True
        assert rv.validate_recipe_slot_capacity("trained", 8, "trained", SLOTS).allowed is False

    def test_expert_cap_is_fifteen(self):
        assert rv.validate_recipe_slot_capacity("expert", 14, "expert", SLOTS).allowed is True
        assert rv.validate_recipe_slot_capacity("expert", 15, "expert", SLOTS).allowed is False

    def test_master_is_unlimited(self):
        assert rv.validate_recipe_slot_capacity("master", 9999, "master", SLOTS).allowed is True

    def test_higher_crafting_tier_may_learn_lower_recipe_tier(self):
        assert rv.validate_recipe_slot_capacity("expert", 0, "basic", SLOTS).allowed is True

    def test_rejects_crafting_tier_absent_from_slots(self):
        with pytest.raises(ValueError, match="crafting_tier"):
            rv.validate_recipe_slot_capacity("grandmaster", 0, "basic", SLOTS)

    def test_rejects_unknown_recipe_tier(self):
        with pytest.raises(ValueError, match="recipe_tier"):
            rv.validate_recipe_slot_capacity("expert", 0, "legendary", SLOTS)


CATALOG = {
    "iron_ingot": {"category": "metal", "tier": 1},
    "steel_ingot": {"category": "metal", "tier": 2},
    "tin_ingot": {"category": "metal", "tier": 1},
    "oak_plank": {"category": "wood", "tier": 1},
}


def _req(material_id, quantity, tier_minimum, substitutable):
    return {
        "material_id": material_id,
        "quantity": quantity,
        "tier_minimum": tier_minimum,
        "substitutable": substitutable,
    }


class TestCheckMaterialRequirements:
    def test_exact_material_sufficient_quantity_satisfies(self):
        required = [_req("iron_ingot", 2, 1, False)]
        result = rv.check_material_requirements(required, {"iron_ingot": 2}, CATALOG)
        assert result.satisfied is True

    def test_insufficient_exact_quantity_unmet(self):
        required = [_req("iron_ingot", 3, 1, False)]
        result = rv.check_material_requirements(required, {"iron_ingot": 2}, CATALOG)
        assert result.satisfied is False
        assert "iron_ingot" in result.reason

    def test_non_substitutable_does_not_use_other_materials(self):
        required = [_req("iron_ingot", 2, 1, False)]
        result = rv.check_material_requirements(required, {"steel_ingot": 5}, CATALOG)
        assert result.satisfied is False

    def test_substitute_same_category_meeting_tier_floor_resolves(self):
        required = [_req("iron_ingot", 2, 1, True)]
        result = rv.check_material_requirements(required, {"steel_ingot": 2}, CATALOG)
        assert result.satisfied is True

    def test_substitute_below_tier_minimum_rejected(self):
        required = [_req("steel_ingot", 1, 2, True)]
        result = rv.check_material_requirements(required, {"tin_ingot": 5}, CATALOG)
        assert result.satisfied is False
        assert "steel_ingot" in result.reason

    def test_substitute_wrong_category_rejected(self):
        required = [_req("iron_ingot", 1, 1, True)]
        result = rv.check_material_requirements(required, {"oak_plank": 5}, CATALOG)
        assert result.satisfied is False

    def test_all_requirements_must_be_met(self):
        required = [_req("iron_ingot", 1, 1, False), _req("oak_plank", 1, 1, False)]
        result = rv.check_material_requirements(required, {"iron_ingot": 1}, CATALOG)
        assert result.satisfied is False
        assert "oak_plank" in result.reason

    def test_empty_requirements_satisfied(self):
        result = rv.check_material_requirements([], {}, CATALOG)
        assert result.satisfied is True


class TestAllocateMaterials:
    """Allocate material requirements disjointly so one item cannot satisfy two costs."""

    def test_named_material_only(self):
        result = rv.allocate_materials([_req("iron_ingot", 2, 1, False)], {"iron_ingot": 2}, CATALOG)
        assert result.satisfied is True
        assert result.by_id == {"iron_ingot": 2}
        assert sorted(result.flat) == ["iron_ingot", "iron_ingot"]

    def test_named_preferred_over_substitute(self):
        result = rv.allocate_materials([_req("iron_ingot", 1, 1, True)], {"iron_ingot": 1, "steel_ingot": 1}, CATALOG)
        assert result.satisfied is True
        assert result.by_id == {"iron_ingot": 1}

    def test_substitute_when_named_absent(self):
        result = rv.allocate_materials([_req("iron_ingot", 2, 1, True)], {"steel_ingot": 2}, CATALOG)
        assert result.satisfied is True
        assert result.by_id == {"steel_ingot": 2}

    def test_below_tier_substitute_rejected(self):
        result = rv.allocate_materials([_req("steel_ingot", 1, 2, True)], {"tin_ingot": 5}, CATALOG)
        assert result.satisfied is False
        assert "steel_ingot" in result.reason

    def test_overlapping_pool_allocates_disjoint_units(self):
        reqs = [_req("iron_ingot", 2, 1, True), _req("iron_ingot", 2, 1, True)]
        result = rv.allocate_materials(reqs, {"iron_ingot": 2, "steel_ingot": 2}, CATALOG)
        assert result.satisfied is True
        assert result.by_id == {"iron_ingot": 2, "steel_ingot": 2}
        assert len(result.flat) == 4

    def test_overlapping_pool_insufficient_fails_where_greedy_would_pass(self):
        reqs = [_req("iron_ingot", 2, 1, True), _req("iron_ingot", 2, 1, True)]
        available = {"iron_ingot": 2, "steel_ingot": 1}
        assert rv.check_material_requirements(reqs, available, CATALOG).satisfied is True
        result = rv.allocate_materials(reqs, available, CATALOG)
        assert result.satisfied is False

    def test_most_constrained_first_does_not_starve_non_substitutable(self):
        reqs = [_req("iron_ingot", 1, 1, True), _req("iron_ingot", 1, 1, False)]
        result = rv.allocate_materials(reqs, {"iron_ingot": 1, "steel_ingot": 1}, CATALOG)
        assert result.satisfied is True
        assert result.by_id == {"iron_ingot": 1, "steel_ingot": 1}

    def test_flat_repeats_by_quantity(self):
        result = rv.allocate_materials([_req("iron_ingot", 3, 1, False)], {"iron_ingot": 3}, CATALOG)
        assert result.flat == ["iron_ingot", "iron_ingot", "iron_ingot"]

    def test_empty_requirements_satisfied(self):
        result = rv.allocate_materials([], {}, CATALOG)
        assert result.satisfied is True
        assert result.flat == []


class TestValidateMagicItemCraftTier:
    """Recipe tiers and skill tiers have different vocabularies."""

    def test_rare_allows_expert_recipe(self):
        assert rv.validate_magic_item_craft_tier("rare", "expert").allowed is True

    def test_rare_allows_master_recipe(self):
        assert rv.validate_magic_item_craft_tier("rare", "master").allowed is True

    def test_rare_refuses_trained_recipe(self):
        result = rv.validate_magic_item_craft_tier("rare", "trained")
        assert result.allowed is False
        assert "expert" in result.reason.lower()

    def test_rare_refuses_basic_recipe(self):
        assert rv.validate_magic_item_craft_tier("rare", "basic").allowed is False

    def test_legendary_requires_master(self):
        assert rv.validate_magic_item_craft_tier("legendary", "master").allowed is True
        assert rv.validate_magic_item_craft_tier("legendary", "expert").allowed is False

    def test_common_and_uncommon_are_unconstrained(self):
        for rarity in ("common", "uncommon"):
            for tier in ("basic", "trained", "expert", "master"):
                assert rv.validate_magic_item_craft_tier(rarity, tier).allowed is True

    def test_unknown_rarity_fails_loud(self):
        with pytest.raises(ValueError):
            rv.validate_magic_item_craft_tier("mythic", "expert")

    def test_unknown_recipe_tier_fails_loud(self):
        with pytest.raises(ValueError):
            rv.validate_magic_item_craft_tier("rare", "untrained")


class TestMagicItemContentInvariant:
    """Crafted magic items follow recipe tiers; quest-only items are exempt."""

    NAMED_RARE_CRAFTABLE = frozenset(
        {
            "blade_of_the_ashmark",
            "thornveld_guardian_shield",
            "cloak_steppe_winds",
            "veil_sight_lens",
            "ring_resonance_dampening",
            "potion_veil_walking",
        }
    )
    NAMED_LEGENDARY_CRAFTABLE = frozenset({"architects_edge", "choirs_silence", "stillheart"})
    NAMED_QUEST_ONLY = frozenset({"thornridges_stand"})

    @staticmethod
    def _load(name: str):
        import json

        content = pack_file(name)
        return json.loads(content.read_text())

    def test_craftable_magic_items_satisfy_tier_gate(self):
        items = self._load("items.json")
        recipes = self._load("recipes.json")
        by_output = {r["output_item"]: r for r in recipes}

        checked = 0
        for it in items:
            if it["rarity"] in ("rare", "legendary") and it["id"] in by_output:
                recipe = by_output[it["id"]]
                result = rv.validate_magic_item_craft_tier(it["rarity"], recipe["tier"])
                assert result.allowed, (
                    f"{it['id']} ({it['rarity']}) is craftable at {recipe['tier']} "
                    f"but violates the magic-tier gate: {result.reason}"
                )
                checked += 1

        assert checked > 0, "no craftable Rare/Legendary item joined a recipe — gate untested"

    def test_named_magic_items_join_tier_correct_recipes(self):
        """Explicit named ids prevent pre-existing rare items from satisfying the craftable inventory."""
        recipes = self._load("recipes.json")
        by_output = {r["output_item"]: r for r in recipes}

        for item_id in self.NAMED_RARE_CRAFTABLE:
            assert item_id in by_output, f"named Rare magic item {item_id} has no recipe"
            tier = by_output[item_id]["tier"]
            assert rv.validate_magic_item_craft_tier("rare", tier).allowed, (
                f"{item_id} (rare) recipe tier {tier} violates Rare->Expert+ gate"
            )

        for item_id in self.NAMED_LEGENDARY_CRAFTABLE:
            assert item_id in by_output, f"named Legendary magic item {item_id} has no recipe"
            tier = by_output[item_id]["tier"]
            assert rv.validate_magic_item_craft_tier("legendary", tier).allowed, (
                f"{item_id} (legendary) recipe tier {tier} violates Legendary->Master gate"
            )

    def test_quest_only_named_item_is_not_craftable(self):
        """A quest-only unique find must not become reproducible."""
        recipes = self._load("recipes.json")
        by_output = {r["output_item"]: r for r in recipes}
        for item_id in self.NAMED_QUEST_ONLY:
            assert item_id not in by_output, f"quest-only named item {item_id} unexpectedly has a recipe"
