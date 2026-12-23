import type { Recipe, Spell } from "@divineruin/shared";
import { sql } from "./db.ts";

export async function availableSpells(
  playerId: string,
  spells: readonly Spell[],
): Promise<Spell[]> {
  if (!spells.some((spell) => spell.retired !== undefined)) return [...spells];
  const rows = await sql<{ spell_id: string }[]>`
    SELECT spell_id FROM public.unfinished_spell_studies(${playerId})
  `;
  const unfinished = new Set(rows.map((row) => row.spell_id));
  return spells.filter((spell) => spell.retired === undefined || unfinished.has(spell.id));
}

export async function availableRecipes(
  playerId: string,
  recipes: readonly Recipe[],
): Promise<Recipe[]> {
  const retiredIds = recipes
    .filter((recipe) => recipe.retired !== undefined)
    .map((recipe) => recipe.id);
  if (retiredIds.length === 0) return [...recipes];
  const rows = await sql<{ recipe_id: string }[]>`
    SELECT recipe_id FROM player_known_recipes
    WHERE player_id = ${playerId} AND recipe_id = ANY(${retiredIds}::text[])
  `;
  const knownIds = new Set(rows.map((row) => row.recipe_id));
  return recipes.filter((recipe) => recipe.retired === undefined || knownIds.has(recipe.id));
}
