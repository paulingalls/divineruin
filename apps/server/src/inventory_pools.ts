import type { InventoryPool } from "@divineruin/shared";
import { validateContentRow } from "./content-schema.ts";

interface CatalogRow {
  id: string;
  data: unknown;
}

export async function parseInventoryPools(
  rows: CatalogRow[],
): Promise<ReadonlyMap<string, InventoryPool>> {
  if (!rows.length) throw new Error("inventory_pools produced no rows");
  const pools = new Map<string, InventoryPool>();
  for (const { id, data } of rows) {
    const pool = await validateContentRow<InventoryPool>(
      "inventory_pools",
      "inventory_pools.json",
      id,
      data,
    );
    pools.set(id, { ...pool, id });
  }
  return pools;
}
