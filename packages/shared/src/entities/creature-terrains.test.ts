import { packFile } from "../../fixtures/pack-file.ts";
import { expect, test } from "bun:test";
import { validateCreatureJson } from "./creature";
import { TERRAIN_TYPE_VALUES } from "./terrain";

const lootRows = (await Bun.file(packFile("loot_tables.json")).json()) as { id: string }[];
const regionRows = (await Bun.file(packFile("regions.json")).json()) as { id: string }[];

const lootIds = new Set(lootRows.map(({ id }) => id));
const regionIds = new Set(regionRows.map(({ id }) => id));
const validateCreatureJsonForPack = (value: string) =>
  validateCreatureJson(value, regionIds, lootIds);

const catalog = (await Bun.file(packFile("creatures.json")).json()) as Record<string, unknown>[];

for (const [value, diagnostic] of [
  [undefined, "terrains: required"],
  ["forest", "terrains: expected array"],
  [[], "terrains: expected non-empty array"],
  [["forest", "atlantis"], "terrains[1]: unknown terrain"],
  [[{}], "terrains[0]: expected string"],
] as const) {
  test(diagnostic, () => {
    const candidate = { ...catalog[0], terrains: value };
    expect(validateCreatureJsonForPack(JSON.stringify([candidate]))).toEqual([diagnostic]);
  });
}

test("creature region checks use the supplied pack", () => {
  const firstRegion = regionRows[0]!.id;
  const raw = JSON.stringify([{ ...catalog[0], home_region: firstRegion, regions: [firstRegion] }]);
  const packWithoutRegion = new Set(regionRows.slice(1).map(({ id }) => id));
  expect(validateCreatureJson(raw, regionIds, lootIds)).toEqual([]);
  expect(validateCreatureJson(raw, packWithoutRegion, lootIds)).toEqual([
    "home_region: unknown region",
    "regions[0]: unknown region",
  ]);
});

test("authored creature terrains use the terrain vocabulary", () => {
  for (const entry of catalog) {
    expect(Array.isArray(entry.terrains)).toBe(true);
    const terrains = entry.terrains as unknown[];
    expect(terrains.length).toBeGreaterThan(0);
    for (const terrain of terrains) {
      expect(typeof terrain).toBe("string");
      expect(TERRAIN_TYPE_VALUES).toContain(terrain as (typeof TERRAIN_TYPE_VALUES)[number]);
    }
  }
});

test("creature JSON resolves loot against the supplied pack", () => {
  const raw = JSON.stringify({ ...catalog[0], loot_table_id: "alternate_loot" });
  expect(validateCreatureJson(raw, regionIds, new Set(["alternate_loot"]))).toEqual([]);
  expect(validateCreatureJson(raw, regionIds, lootIds)).toEqual([
    "loot_table_id: unknown loot table",
  ]);
});
