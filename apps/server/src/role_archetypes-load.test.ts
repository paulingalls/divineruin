import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import { test, expect, describe } from "bun:test";
import { parseRoleArchetypeRow } from "./role_archetypes.ts";

const ARCHETYPES_PATH = packFile("role_archetypes.json");

async function loadArchetypes(): Promise<Record<string, unknown>[]> {
  const raw = (await Bun.file(ARCHETYPES_PATH).json()) as unknown;
  if (!Array.isArray(raw)) throw new Error("role_archetypes.json is not an array");
  return raw as Record<string, unknown>[];
}

describe("role_archetypes.json — parseRoleArchetypeRow conformance", () => {
  test("all rows preserve authored role and combat fields", async () => {
    const rows = await loadArchetypes();
    expect(rows.length).toBeGreaterThan(0);
    for (const row of rows) {
      const parsed = await parseRoleArchetypeRow(String(row.id), row);
      expect(parsed.role_type).toEqual(row.role_type as typeof parsed.role_type);
      const stats = row.combat_stats as (typeof parsed)["combat_stats"];
      expect(parsed.combat_stats).toEqual(
        stats && {
          ...stats,
          save_proficiencies: stats.save_proficiencies ?? [],
          passives: stats.passives ?? [],
          actives: stats.actives ?? [],
        },
      );
    }
  });
});
