import { shippedPackPendingFile } from "../../../packages/shared/fixtures/pack-file";
shippedPackPendingFile();

import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import { expect, test } from "bun:test";
import { parseItemRow } from "./items.ts";
import type { InventoryPool } from "@divineruin/shared";
import { validateInventoryPools } from "./inventory_pools.ts";

const items = (await Bun.file(
  packFile("items.json"),
).json()) as import("@divineruin/shared").Item[];
const pools = (await Bun.file(packFile("inventory_pools.json")).json()) as ({ id: string } & Record<
  string,
  unknown
>)[];
const rows = <T extends { id: string }>(data: T[]) =>
  data.map((row) => ({ id: row.id, data: row }));

async function poolCatalog(): Promise<ReadonlyMap<string, InventoryPool>> {
  await validateInventoryPools(rows(pools));
  return new Map(pools.map((pool) => [pool.id, pool as unknown as InventoryPool]));
}

test("the server admits the authored inventory pools", async () => {
  await validateInventoryPools(rows(pools));
});

test("the masterwork rotation projects its authored weapon profiles", async () => {
  const catalog = await poolCatalog();
  const rotation = [...catalog.values()]
    .flatMap((pool) => pool.tier_3_items)
    .filter((row) => row.rotation_group === "masterwork_weapons");
  expect(rotation.length).toBeGreaterThan(0);
  for (const row of rotation) {
    const authored = items.find((item) => item.id === row.item_id);
    const variant = await parseItemRow(row.item_id, authored);
    expect(variant.damage_dice).toBe(authored?.damage_dice);
    expect(variant.damage_bonus).toBe(authored?.damage_bonus);
  }
});
