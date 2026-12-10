import { validateContentRow } from "./content-schema.ts";
import { sql } from "./db.ts";

export async function validateLocationRow(id: string, raw: unknown): Promise<void> {
  await validateContentRow("location", "locations.json", id, raw);
}

export async function loadLocations(): Promise<void> {
  const rows = await sql<{ id: string; data: unknown }[]>`SELECT id, data FROM locations`;
  for (const { id, data } of rows) {
    await validateLocationRow(id, data);
  }
  console.log(`Validated ${rows.length} locations`);
}
