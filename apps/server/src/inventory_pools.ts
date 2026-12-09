import { validateContentRow } from "./content-schema.ts";

interface CatalogRow {
  id: string;
  data: unknown;
}

export async function validateInventoryPools(rows: CatalogRow[]): Promise<void> {
  if (!rows.length) throw new Error("inventory_pools produced no rows");
  for (const { id, data } of rows) {
    await validateContentRow("inventory_pools", "inventory_pools.json", id, data);
  }
}
