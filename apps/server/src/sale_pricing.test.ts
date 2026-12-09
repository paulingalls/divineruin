import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import { expect, test } from "bun:test";
import type { InventoryPool } from "@divineruin/shared";

import cases from "../../../packages/shared/fixtures/sale-price-cases.json";
import { parsePricingRow } from "./pricing.ts";
import { validateInventoryPools } from "./inventory_pools.ts";
import { quoteSale } from "./sale_pricing.ts";

const inventoryPools = (await Bun.file(packFile("inventory_pools.json")).json()) as ({
  id: string;
} & Record<string, unknown>)[];
const npcs = (await Bun.file(packFile("npcs.json")).json()) as import("@divineruin/shared").Npc[];
const pricingRows = (await Bun.file(packFile("pricing.json")).json()) as Record<string, unknown>[];

await validateInventoryPools(inventoryPools.map((pool) => ({ id: pool.id, data: pool })));
const pools = new Map(inventoryPools.map((pool) => [pool.id, pool as unknown as InventoryPool]));
const saleCases = cases.filter((row) => !row.npc);

if (!saleCases.length || new Set(cases.map((row) => row.id)).size !== cases.length) {
  throw new Error("sale price cases must be nonempty with unique ids");
}
for (const row of saleCases) {
  test(`sale quote: ${row.id}`, async () => {
    const pricing = await parsePricingRow(pricingRows[0]);
    if (!row.item || !row.kind || !row.disposition)
      throw new Error(`Missing sale fields: ${row.id}`);
    const pool = row.pool == null ? undefined : pools.get(row.pool);
    if (row.pool != null && !pool) throw new Error(`unknown fixture pool ${row.pool}`);
    expect(
      quoteSale(row.item, pricing, {
        kind: row.kind,
        disposition: row.disposition,
        pool,
        pools: new Map([...pools].filter(([id]) => npcs.some((npc) => npc.inventory_pool === id))),
      }),
    ).toEqual(row.expected);
  });
}
