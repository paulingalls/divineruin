import type { Recipe } from "@divineruin/shared";
import { sql } from "./db.ts";
import { validateContentRow } from "./content-schema.ts";

let recipes: ReadonlyMap<string, Recipe> = new Map();

export function getRecipe(id: string): Recipe | undefined {
  return recipes.get(id);
}

export function listRecipes(): Recipe[] {
  return Array.from(recipes.values());
}

export function setRecipes(map: ReadonlyMap<string, Recipe>): void {
  recipes = map;
}

// Real-world async wait derived from async_cycles (the spec's crafting-duration
// field): 4h per cycle, with a 15-min floor for instant (0-cycle) field recipes.
// max = 2*min preserves the ~2x spread of the old hand-tuned durations.
const CRAFT_CYCLE_SECONDS = 14400; // 4h
const CRAFT_FLOOR_SECONDS = 900; // 15min

/** Flatten a recipe's MaterialReq[] into a material-id list, repeated by quantity. */
export function recipeMaterialIds(recipe: Recipe): string[] {
  return recipe.materials.flatMap((m) => Array<string>(m.quantity).fill(m.material_id));
}

/** Crafting-activity real-world wait window (seconds) from the recipe's async_cycles. */
export function craftingDurationSeconds(recipe: Recipe): { min: number; max: number } {
  const min =
    recipe.async_cycles > 0 ? recipe.async_cycles * CRAFT_CYCLE_SECONDS : CRAFT_FLOOR_SECONDS;
  return { min, max: min * 2 };
}

function projectMaterial(material: Recipe["materials"][number]): Recipe["materials"][number] {
  const { material_id, quantity, tier_minimum, substitutable } = material;
  return { material_id, quantity, tier_minimum, substitutable };
}

export async function parseRecipeRow(id: string, raw: unknown): Promise<Recipe> {
  const data = await validateContentRow<Recipe>("recipes", "recipes.json", id, raw);
  return {
    id,
    name: data.name,
    category: data.category,
    tier: data.tier,
    materials: data.materials.map(projectMaterial),
    optional_materials: data.optional_materials.map(projectMaterial),
    tainted_materials: data.tainted_materials,
    workspace_required: data.workspace_required,
    crafting_dc: data.crafting_dc,
    time: data.time,
    async_cycles: data.async_cycles,
    output_item: data.output_item,
    output_quantity: data.output_quantity,
    study_cost: data.study_cost,
    discovery_sources: data.discovery_sources,
    narration_cues: data.narration_cues,
  };
}

export async function loadRecipes(): Promise<void> {
  const rows = await sql<{ id: string; data: unknown }[]>`
    SELECT id, data FROM recipes
  `;
  const map = new Map<string, Recipe>();
  for (const row of rows) {
    map.set(row.id, await parseRecipeRow(row.id, row.data));
  }
  recipes = map;
  console.log(`Loaded ${map.size} recipes`);
}
