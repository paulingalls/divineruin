import { validateContentRow } from "./content-schema.ts";
import { sql } from "./db.ts";

export async function loadMaterialsCatalog(): Promise<void> {
  const rows = await sql<{ id: string; data: unknown }[]>`SELECT id, data FROM materials_catalog`;
  if (rows.length === 0) throw new Error("materials_catalog produced no rows");
  for (const { id, data } of rows) {
    await validateContentRow("materials_catalog", "materials_catalog.json", id, data);
  }
}
