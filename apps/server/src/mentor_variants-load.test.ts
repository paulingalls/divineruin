import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import { test, expect, describe } from "bun:test";
import { parseMentorVariantRow } from "./mentor_variants.ts";

const VARIANTS_PATH = packFile("mentor_variants.json");
const ABILITIES_PATH = packFile("archetype_abilities.json");
const NPCS_PATH = packFile("npcs.json");

const VARIANT_COUNT = 88;
const MARTIAL_ARCHETYPES = new Set(["warrior", "guardian", "skirmisher", "rogue", "spy", "bard"]);

async function loadJson<T>(path: string): Promise<T> {
  return (await Bun.file(path).json()) as T;
}

async function loadVariants(): Promise<Record<string, unknown>[]> {
  const raw = await loadJson<unknown>(VARIANTS_PATH);
  if (!Array.isArray(raw)) throw new Error("mentor_variants.json is not an array");
  return raw as Record<string, unknown>[];
}

describe("mentor_variants.json — parseMentorVariantRow conformance", () => {
  test(`exactly ${VARIANT_COUNT} entries, each parses via the production loader`, async () => {
    const rows = await loadVariants();
    expect(rows).toHaveLength(VARIANT_COUNT);
    for (const row of rows) {
      const id = typeof row.id === "string" ? row.id : "<no-id>";
      expect(() => parseMentorVariantRow(id, row)).not.toThrow();
    }
  });

  test("ids are unique", async () => {
    // Seed upserts by id, so a duplicate id silently seeds fewer distinct DB rows
    // while the count and 2-per-technique checks still pass. Pin uniqueness here.
    const rows = await loadVariants();
    const ids = rows.map((row) => String(row.id));
    expect(new Set(ids).size).toBe(ids.length);
  });

  test("every ability_id is a real martial elective technique", async () => {
    const abilities =
      await loadJson<{ id: string; archetype_id: string; ability_type: string }[]>(ABILITIES_PATH);
    const martialElectives = new Set(
      abilities
        .filter((a) => MARTIAL_ARCHETYPES.has(a.archetype_id) && a.ability_type === "elective")
        .map((a) => a.id),
    );
    for (const row of await loadVariants()) {
      const variant = parseMentorVariantRow(String(row.id), row);
      expect(
        martialElectives.has(variant.ability_id),
        `${variant.id} -> unknown elective ${variant.ability_id}`,
      ).toBe(true);
    }
  });

  test("every mentor_id is an existing NPC", async () => {
    const npcs = await loadJson<{ id: string }[]>(NPCS_PATH);
    const npcIds = new Set(npcs.map((n) => n.id));
    for (const row of await loadVariants()) {
      const variant = parseMentorVariantRow(String(row.id), row);
      expect(
        npcIds.has(variant.mentor_id),
        `${variant.id} -> unknown mentor ${variant.mentor_id}`,
      ).toBe(true);
    }
  });

  test("every martial elective has exactly 2 variants (the swap-rule guarantee)", async () => {
    const byAbility = new Map<string, number>();
    for (const row of await loadVariants()) {
      const variant = parseMentorVariantRow(String(row.id), row);
      byAbility.set(variant.ability_id, (byAbility.get(variant.ability_id) ?? 0) + 1);
    }
    expect(byAbility.size).toBe(44);
    for (const [ability, count] of byAbility) {
      expect(count, `${ability} has ${count} variants, expected 2`).toBe(2);
    }
  });
});
