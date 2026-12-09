import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import { test, expect, describe } from "bun:test";
import { parseRoleArchetypeRow } from "./role_archetypes.ts";

const ARCHETYPES_PATH = packFile("role_archetypes.json");

const ARCHETYPE_COUNT = 19;
const ROLE_TYPE_COUNTS = { civilian: 11, military: 5, specialist: 3 };
const COMBATANTS = ["guard", "soldier_ashmark", "assassin_rogue", "mage", "priest"];
const NON_COMBATANTS = ["scholar_sage", "stablemaster"];
async function loadArchetypes(): Promise<Record<string, unknown>[]> {
  const raw = (await Bun.file(ARCHETYPES_PATH).json()) as unknown;
  if (!Array.isArray(raw)) throw new Error("role_archetypes.json is not an array");
  return raw as Record<string, unknown>[];
}

describe("role_archetypes.json — parseRoleArchetypeRow conformance", () => {
  test(`exactly ${ARCHETYPE_COUNT} entries`, async () => {
    const rows = await loadArchetypes();
    expect(rows).toHaveLength(ARCHETYPE_COUNT);
  });

  test("ids are unique", async () => {
    const ids = (await loadArchetypes()).map((r) => String(r.id));
    expect(new Set(ids).size).toBe(ids.length);
  });

  test("role_type split is 11 civilian / 5 military / 3 specialist", async () => {
    const counts: Record<string, number> = {};
    for (const row of await loadArchetypes()) {
      const a = await parseRoleArchetypeRow(String(row.id), row);
      counts[a.role_type] = (counts[a.role_type] ?? 0) + 1;
    }
    expect(counts).toEqual(ROLE_TYPE_COUNTS);
  });

  test("combatants carry combat_stats; pure non-combatants are null", async () => {
    const byId = new Map(
      await Promise.all(
        (await loadArchetypes()).map(
          async (r) => [String(r.id), await parseRoleArchetypeRow(String(r.id), r)] as const,
        ),
      ),
    );
    for (const id of COMBATANTS) expect(byId.get(id)?.combat_stats).not.toBeNull();
    for (const id of NON_COMBATANTS) expect(byId.get(id)?.combat_stats).toBeNull();
  });
});
