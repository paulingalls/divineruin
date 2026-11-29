import type { ItemArtTemplate } from "@divineruin/shared";
import { sql } from "./db.ts";
import { parseJsonb } from "./parse-jsonb.ts";

function itemImage(item: Record<string, unknown>): string | undefined {
  const assetId = (item.art_template as ItemArtTemplate | undefined)?.asset_id;
  if (assetId) return `/api/assets/images/${assetId}`;
}

export async function inventorySnapshot(playerId: string, tx = sql) {
  const rows: {
    inventory_revision: string;
    item_id: string | null;
    tainted: boolean;
    stolen_from: string | null;
    item_data: unknown;
    material_data: unknown;
    slot_data: unknown;
  }[] = await tx`
    SELECT p.inventory_revision::text, pi.item_id, pi.tainted, pi.stolen_from, i.data AS item_data, m.data AS material_data, pi.data AS slot_data
    FROM players p
    LEFT JOIN player_inventory pi ON pi.player_id = p.player_id
    LEFT JOIN items i ON i.id = pi.item_id
    LEFT JOIN materials_catalog m ON m.id = pi.item_id
    WHERE p.player_id = ${playerId}
    ORDER BY pi.item_id, pi.tainted, pi.stolen_from NULLS FIRST
  `;
  if (!rows.length) throw new Error(`Unknown inventory owner ${playerId}`);
  const inventory = rows
    .filter((row) => row.item_id !== null)
    .map((row) => {
      if (row.item_data == null && row.material_data == null)
        throw new Error(`Inventory id ${row.item_id} has no catalog entry`);
      const item = { ...parseJsonb(row.item_data ?? row.material_data) };
      if (row.item_data == null) item.type = "material";
      item.slot_info = parseJsonb(row.slot_data);
      item.tainted = row.tainted;
      item.stolen_from = row.stolen_from;
      const image = itemImage(item);
      if (image) item.image_url = image;
      return item;
    });
  return { player_id: playerId, inventory_revision: rows[0]!.inventory_revision, inventory };
}
