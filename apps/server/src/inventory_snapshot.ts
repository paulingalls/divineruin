import { validateContentRow } from "./content-schema.ts";
import { sql } from "./db.ts";
import { parseJsonb } from "./parse-jsonb.ts";

type InventorySnapshot = {
  player_id: string;
  inventory_revision: string;
  inventory: Record<string, unknown>[];
};

export async function inventorySnapshot(playerId: string, tx = sql): Promise<InventorySnapshot> {
  const [row] = await tx<{ snapshot: unknown }[]>`
    SELECT inventory_snapshot(${playerId}) AS snapshot
  `;
  return validateContentRow<InventorySnapshot>(
    "wire/inventory_snapshot",
    "wire/inventory_snapshot.schema.json",
    playerId,
    parseJsonb(row!.snapshot),
  );
}
