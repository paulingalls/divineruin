import { shippedPackPendingFile } from "../../../packages/shared/fixtures/pack-file";
shippedPackPendingFile();

import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import { test, expect, describe } from "bun:test";
import { parseRecipeRow } from "./recipes.ts";

const RECIPES_PATH = packFile("recipes.json");
const MATERIALS_PATH = packFile("materials_catalog.json");
const ITEMS_PATH = packFile("items.json");

const ALLOWED_CATEGORIES = new Set([
  "weapon",
  "armor",
  "consumable",
  "tool",
  "enchantment",
  "ammunition",
]);
const MIN_RECIPE_COUNT = 70;
const MIN_MATERIAL_COUNT = 40;

async function loadArray(path: string, label: string): Promise<unknown[]> {
  const raw: unknown = await Bun.file(path).json();
  if (!Array.isArray(raw)) throw new Error(`${label} is not an array`);
  return raw as unknown[];
}

async function loadRecipes() {
  const rows = await loadArray(RECIPES_PATH, "recipes.json");
  expect(rows.length).toBeGreaterThanOrEqual(MIN_RECIPE_COUNT);
  const ids = new Set<string>();
  return Promise.all(
    rows.map((row, index) => {
      if (!row || typeof row !== "object" || Array.isArray(row)) {
        throw new Error(`recipes.json[${index}] is not an object`);
      }
      const raw = row as Record<string, unknown>;
      if (typeof raw.id !== "string" || raw.id.length === 0) {
        throw new Error(`recipes.json[${index}].id is not a non-empty string`);
      }
      if (ids.has(raw.id)) throw new Error(`recipes.json[${raw.id}].id is duplicated`);
      ids.add(raw.id);
      return parseRecipeRow(raw.id, raw);
    }),
  );
}

describe("materials_catalog.json — M5.1 conformance", () => {
  test("at least 40 authored materials", async () => {
    expect(
      (await loadArray(MATERIALS_PATH, "materials_catalog.json")).length,
    ).toBeGreaterThanOrEqual(MIN_MATERIAL_COUNT);
  });
});

describe("recipes.json — M5.1 Recipe conformance", () => {
  test("≥70 recipes load through the real recipe parser with unique IDs", async () => {
    await loadRecipes();
  });

  test("all 6 recipe categories are represented", async () => {
    const recipes = await loadRecipes();
    const seen = new Set<string>(recipes.map((r) => r.category));
    for (const cat of ALLOWED_CATEGORIES) {
      if (!seen.has(cat)) throw new Error(`no recipe in category '${cat}'`);
    }
  });

  test("a recipe whose id names a real item produces that item", async () => {
    const recipes = await loadRecipes();
    const items = (await loadArray(ITEMS_PATH, "items.json")) as Array<Record<string, unknown>>;
    const itemIds = new Set(items.map((i) => i.id as string));
    const violations: string[] = [];
    for (const r of recipes) {
      const rid = r.id;
      const out = r.output_item;
      if (itemIds.has(rid) && out !== rid) {
        violations.push(`recipe '${rid}' outputs '${out}' instead of '${rid}'`);
      }
    }
    if (violations.length > 0) {
      throw new Error(`Wide invariant violation: ${violations.join("; ")}`);
    }
  });
});
