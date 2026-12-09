import type { God } from "@divineruin/shared";
import { validateContentRow } from "./content-schema.ts";
import { sql } from "./db.ts";
import { parseJsonb } from "./parse-jsonb.ts";

type CatalogRow = { id: string; data: unknown };
let kaelen: God | undefined;

export async function parseGodCatalog(profiles: CatalogRow[]): Promise<God> {
  const gods = await Promise.all(
    profiles.map(({ id, data }) =>
      validateContentRow<God>("gods", "gods.json", id, parseJsonb<unknown>(data)),
    ),
  );
  const kaelen = gods.find(({ god_id }) => god_id === "kaelen");
  if (!kaelen) throw new Error("god_agent_state: missing Kaelen in the gods catalog");
  return kaelen;
}

export async function loadGods(): Promise<void> {
  const profiles = await sql<CatalogRow[]>`SELECT god_id AS id, data FROM god_agent_state`;
  kaelen = await parseGodCatalog(profiles);
}

export function getKaelen(): God {
  if (!kaelen) throw new Error("god_agent_state: gods catalog has not loaded");
  return kaelen;
}
