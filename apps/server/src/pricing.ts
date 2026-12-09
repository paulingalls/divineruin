import { sql } from "./db.ts";
import { validateContentRow } from "./content-schema.ts";

export async function parsePricingRow(raw: unknown): Promise<void> {
  await validateContentRow("pricing", "pricing.json", "economy", raw);
}

export async function loadPricing(): Promise<void> {
  const rows = await sql<{ data: unknown }[]>`SELECT data FROM pricing WHERE id = 'economy'`;
  if (rows.length === 0) throw new Error("pricing: no 'economy' row in the pricing table");
  await parsePricingRow(rows[0]!.data);
  console.log("Loaded economy pricing");
}
