import { validateGods, type God } from "@divineruin/shared";
import { listArchetypes } from "./archetypes.ts";
import { sql } from "./db.ts";
import { asRecord } from "./parse-helpers.ts";
import { parseJsonb } from "./parse-jsonb.ts";

type CatalogRow = { id: string; data: unknown };

export function parseGodCatalog(
  profiles: CatalogRow[],
  archetypeIds: readonly string[],
  registry: CatalogRow[],
): God {
  const implementations = registry.find(({ id }) => id === "engine_implementations");
  if (!implementations)
    throw new Error("engine_implementations: missing 'engine_implementations' row");
  const gods = validateGods(
    profiles.map(({ data }) => parseJsonb<unknown>(data)),
    {
      archetypeIds,
      implementations: asRecord(
        parseJsonb<unknown>(implementations.data),
        "engine_implementations",
      ),
    },
  );
  const kaelen = gods.find(({ god_id }) => god_id === "kaelen");
  if (!kaelen) throw new Error("god_agent_state: missing Kaelen in the gods catalog");
  return kaelen;
}

let kaelen: God | undefined;

export async function loadGods(): Promise<void> {
  const [profiles, registry] = await Promise.all([
    sql<CatalogRow[]>`SELECT god_id AS id, data FROM god_agent_state`,
    sql<CatalogRow[]>`SELECT id, data FROM engine_implementations`,
  ]);
  kaelen = parseGodCatalog(
    profiles,
    listArchetypes().map(({ id }) => id),
    registry,
  );
}

export function getKaelen(): God {
  if (!kaelen) throw new Error("god_agent_state: gods catalog has not loaded");
  return kaelen;
}
