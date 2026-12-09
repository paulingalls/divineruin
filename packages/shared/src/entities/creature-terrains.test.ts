import regionRows from "../../../../content/regions.json";
import { expect, test } from "bun:test";
import { validateCreatureJson } from "./creature";
import { TERRAIN_TYPE_VALUES } from "./terrain";

const regionIds = new Set(regionRows.map(({ id }) => id));
const validateCreatureJsonForPack = (value: string) => validateCreatureJson(value, regionIds);

const catalog = (await Bun.file(
  new URL("../../../../content/creatures.json", import.meta.url),
).json()) as Record<string, unknown>[];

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
  expect(validateCreatureJson(raw, regionIds)).toEqual([]);
  expect(validateCreatureJson(raw, packWithoutRegion)).toEqual([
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
