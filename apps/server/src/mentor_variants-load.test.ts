import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import { test, expect, describe } from "bun:test";
import { parseMentorVariantRow } from "./mentor_variants.ts";

const VARIANTS_PATH = packFile("mentor_variants.json");
async function loadJson<T>(path: string): Promise<T> {
  return (await Bun.file(path).json()) as T;
}

async function loadVariants(): Promise<Record<string, unknown>[]> {
  const raw = await loadJson<unknown>(VARIANTS_PATH);
  if (!Array.isArray(raw)) throw new Error("mentor_variants.json is not an array");
  return raw as Record<string, unknown>[];
}

describe("mentor_variants.json — parseMentorVariantRow conformance", () => {
  test("preserves every authored variant's fields", async () => {
    const rows = await loadVariants();
    expect(rows.length).toBeGreaterThan(0);
    for (const row of rows) {
      expect(await parseMentorVariantRow(String(row.id), row)).toMatchObject(row);
    }
  });
});
