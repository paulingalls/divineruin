import { test, expect, describe } from "bun:test";
import type { Recipe } from "@divineruin/shared";
import {
  parseRecipeRow,
  getRecipe,
  listRecipes,
  setRecipes,
  recipeMaterialIds,
} from "./recipes.ts";

function validRecipeData(): Record<string, unknown> {
  return {
    id: "steel_longsword",
    name: "Steel Longsword",
    category: "weapon",
    tier: "expert",
    materials: [
      { material_id: "brannock_steel", quantity: 2, tier_minimum: 2, substitutable: false },
    ],
    optional_materials: [],
    tainted_materials: false,
    workspace_required: "forge",
    crafting_dc: 16,
    crafting_npc_id: "fixture_artisan",
    time: "3 days",
    duration_min_seconds: 43200,
    duration_max_seconds: 86400,
    output_item: "longsword_guild",
    output_quantity: 1,
    study_cost: 4,
    discovery_sources: ["grimjaw_blacksmith"],
    narration_cues: { success: "A fine longsword.", failure: "The blade cracks." },
  };
}

describe("recipe accessors", () => {
  test("getRecipe / listRecipes reflect setRecipes", async () => {
    const a = await parseRecipeRow("steel_longsword", validRecipeData());
    const b = await parseRecipeRow("iron_sword", {
      ...validRecipeData(),
      name: "Iron Sword",
      tier: "trained",
      crafting_dc: 13,
      study_cost: 2,
      duration_min_seconds: 14400,
      duration_max_seconds: 28800,
      workspace_required: "forge",
    });
    setRecipes(
      new Map<string, Recipe>([
        [a.id, a],
        [b.id, b],
      ]),
    );
    expect(getRecipe("steel_longsword")?.name).toBe("Steel Longsword");
    expect(getRecipe("iron_sword")?.tier).toBe("trained");
    expect(getRecipe("nonexistent")).toBeUndefined();
    expect(
      listRecipes()
        .map((r) => r.id)
        .sort(),
    ).toEqual(["iron_sword", "steel_longsword"]);
  });
});

describe("recipeMaterialIds — flatten MaterialReq[] by quantity", () => {
  test("repeats each material_id by its quantity, in order", async () => {
    const r = await parseRecipeRow("x", {
      ...validRecipeData(),
      materials: [
        { material_id: "iron_ingot", quantity: 3, tier_minimum: 1, substitutable: false },
        { material_id: "oak_wood", quantity: 1, tier_minimum: 1, substitutable: true },
      ],
    });
    expect(recipeMaterialIds(r)).toEqual(["iron_ingot", "iron_ingot", "iron_ingot", "oak_wood"]);
  });

  test("quantity-1 single material yields a one-element list", async () => {
    const r = await parseRecipeRow("x", validRecipeData());
    expect(recipeMaterialIds(r)).toEqual(["brannock_steel", "brannock_steel"]);
  });
});
