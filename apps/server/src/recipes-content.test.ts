import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import { expect, test } from "bun:test";
import type { Recipe } from "@divineruin/shared";
import { parseRecipeRow } from "./recipes.ts";

test("fixture recipes preserve their fields through the server parser", async () => {
  const rows = (await Bun.file(packFile("recipes.json")).json()) as Recipe[];
  expect(rows.length).toBeGreaterThan(0);
  expect(new Set(rows.map((row) => row.id)).size).toBe(rows.length);

  const items = (await Bun.file(packFile("items.json")).json()) as { id: string }[];
  const itemIds = new Set(items.map((item) => item.id));
  const matchingRecipes = [];
  for (const row of rows) {
    const recipe = await parseRecipeRow(row.id, row);
    expect(recipe, row.id).toEqual(row);
    if (itemIds.has(recipe.id)) matchingRecipes.push(recipe);
  }

  expect(matchingRecipes.length).toBeGreaterThan(0);
  for (const recipe of matchingRecipes) {
    expect(recipe.output_item, recipe.id).toBe(recipe.id);
  }
});
