import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import { test, expect, describe } from "bun:test";
import type { Recipe } from "@divineruin/shared";
import {
  parseRecipeRow,
  getRecipe,
  listRecipes,
  setRecipes,
  recipeMaterialIds,
  craftingDurationSeconds,
} from "./recipes.ts";

function validRecipeData(): Record<string, unknown> {
  return {
    id: "steel_longsword",
    name: "Steel Longsword",
    category: "weapon",
    tier: "expert",
    materials: [
      { material_id: "keldaran_steel", quantity: 2, tier_minimum: 2, substitutable: false },
    ],
    optional_materials: [],
    tainted_materials: false,
    workspace_required: "forge",
    crafting_dc: 16,
    time: "3 days",
    async_cycles: 3,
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
      async_cycles: 1,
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
    expect(recipeMaterialIds(r)).toEqual(["keldaran_steel", "keldaran_steel"]);
  });
});

describe("craftingDurationSeconds — async_cycles policy", () => {
  function withCycles(async_cycles: number) {
    return parseRecipeRow("x", { ...validRecipeData(), async_cycles });
  }
  test("0-cycle (instant) recipes get the 15-min floor, max = 2x", async () => {
    expect(craftingDurationSeconds(await withCycles(0))).toEqual({ min: 900, max: 1800 });
  });
  test("1 cycle = 4h-8h (matches old iron_sword range)", async () => {
    expect(craftingDurationSeconds(await withCycles(1))).toEqual({ min: 14400, max: 28800 });
  });
  test("higher cycles scale linearly (3 -> 12h-24h, 6 -> 24h-48h)", async () => {
    expect(craftingDurationSeconds(await withCycles(3))).toEqual({ min: 43200, max: 86400 });
    expect(craftingDurationSeconds(await withCycles(6))).toEqual({ min: 86400, max: 172800 });
  });
});

// Content-parity guard (retro-try-wait-window-parity): assert each SHIPPED recipe's
// wait window lands in the band intended for its tier, so a recipe authored with the
// wrong async_cycles — especially a non-basic recipe that silently floors to the 15-min
// CRAFT_FLOOR — is caught here rather than discovered in play. The async_cycles->duration
// FUNCTION is pinned above; this pins the CONTENT against that function.
describe("craftingDurationSeconds — content wait-window parity", () => {
  const EXACT_MIN: Record<string, number> = {
    basic: 900, // field-craft floor, fast by design
    trained: 14400, // 1 cycle
    master: 86400, // 6 cycles
  };
  const EXPERT_MIN_RANGE = { lo: 43200, hi: 57600 }; // 3-4 cycles

  test("every shipped recipe's duration matches its tier band (no floor-to-900s drift)", async () => {
    const RECIPES_PATH = packFile("recipes.json");
    const raw = (await Bun.file(RECIPES_PATH).json()) as Array<{ id: string; tier: string }>;
    for (const entry of raw) {
      const recipe = await parseRecipeRow(entry.id, entry);
      const { min, max } = craftingDurationSeconds(recipe);
      expect(max).toBe(min * 2);
      if (recipe.tier !== "basic") {
        expect(min).toBeGreaterThan(900);
      }
      if (recipe.tier === "expert") {
        expect(min).toBeGreaterThanOrEqual(EXPERT_MIN_RANGE.lo);
        expect(min).toBeLessThanOrEqual(EXPERT_MIN_RANGE.hi);
      } else {
        const expectedMin = EXACT_MIN[recipe.tier];
        if (expectedMin === undefined)
          throw new Error(`no wait-window band for tier ${recipe.tier}`);
        expect(min).toBe(expectedMin);
      }
    }
  });
});
