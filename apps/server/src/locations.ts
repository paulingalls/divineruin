import { validateContentRow } from "./content-schema.ts";
import { sql } from "./db.ts";

type LocationRisk = { id: string; danger_level?: number };

let locations: ReadonlyMap<string, LocationRisk> = new Map();

export function listLocations(): LocationRisk[] {
  return [...locations.values()];
}

export function setLocations(map: ReadonlyMap<string, LocationRisk>): void {
  locations = map;
}

export async function parseLocationRow(id: string, raw: unknown): Promise<LocationRisk> {
  const { danger_level } = await validateContentRow<LocationRisk>(
    "location",
    "locations.json",
    id,
    raw,
  );
  return { id, danger_level };
}

export async function loadLocations(): Promise<void> {
  const rows = await sql<{ id: string; data: unknown }[]>`SELECT id, data FROM locations`;
  const map = new Map<string, LocationRisk>();
  for (const row of rows) {
    map.set(row.id, await parseLocationRow(row.id, row.data));
  }
  locations = map;
  console.log(`Loaded ${map.size} locations`);
}
