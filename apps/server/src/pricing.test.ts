import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import { expect, test } from "bun:test";
import { parsePricingRow } from "./pricing.ts";

test("the authored economy row passes server startup validation", async () => {
  const rows = (await Bun.file(packFile("pricing.json")).json()) as { id: string }[];
  expect(await parsePricingRow(rows.find((row) => row.id === "economy"))).toBeUndefined();
});
