import pytest
from pack_files import pack_file

import recipe_validation as rv

# Certifies authored rare and legendary crafting recipes and quest-only items.
pytestmark = pytest.mark.pack_acceptance


class TestMagicItemContentInvariant:
    """Crafted magic items follow recipe tiers; quest-only items are exempt."""

    NAMED_RARE_CRAFTABLE = frozenset(
        {
            "blade_of_the_ashmark",
            "thornwall_guardian_shield",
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
