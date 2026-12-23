import { catalogCell } from "./release-context.ts";
import type { Recipe } from "@divineruin/shared";
import { sql } from "./db.ts";
import { validateContentRow } from "./content-schema.ts";

const recipes = catalogCell<ReadonlyMap<string, Recipe>>("recipes", new Map());

export function getRecipe(id: string): Recipe | undefined {
  return recipes.get().get(id);
}

export function listRecipes(): Recipe[] {
  return Array.from(recipes.get().values());
}

export function setRecipes(map: ReadonlyMap<string, Recipe>): void {
  recipes.set(map);
}

/** Flatten a recipe's MaterialReq[] into a material-id list, repeated by quantity. */
export function recipeMaterialIds(recipe: Recipe): string[] {
  return recipe.materials.flatMap((m) => Array<string>(m.quantity).fill(m.material_id));
}

function projectMaterial(material: Recipe["materials"][number]): Recipe["materials"][number] {
  const { material_id, quantity, tier_minimum, substitutable } = material;
  return { material_id, quantity, tier_minimum, substitutable };
}

export async function parseRecipeRow(id: string, raw: unknown): Promise<Recipe> {
  const data = await validateContentRow<Recipe>("recipes", "recipes.json", id, raw);
  return {
    id,
    ...(data.retired === undefined ? {} : { retired: data.retired }),
    name: data.name,
    category: data.category,
    tier: data.tier,
    materials: data.materials.map(projectMaterial),
    optional_materials: data.optional_materials.map(projectMaterial),
    tainted_materials: data.tainted_materials,
    workspace_required: data.workspace_required,
    crafting_dc: data.crafting_dc,
    crafting_npc_id: data.crafting_npc_id,
    time: data.time,
    duration_min_seconds: data.duration_min_seconds,
    duration_max_seconds: data.duration_max_seconds,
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
  recipes.set(map);
  console.log(`Loaded ${map.size} recipes`);
}
