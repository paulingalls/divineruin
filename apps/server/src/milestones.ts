import { catalogCell } from "./release-context.ts";
import type { Milestone } from "@divineruin/shared";
import { sql } from "./db.ts";
import { validateContentRow } from "./content-schema.ts";

const milestones = catalogCell<ReadonlyMap<string, Milestone>>("milestones", new Map());

// getMilestone is fail-loud (throws on unknown); getArchetypeMilestones is a list query
// returning [] for unknown — constraint m22-ability-accessor-semantics, mirroring Python.
export function getMilestone(id: string): Milestone {
  const milestone = milestones.get().get(id);
  if (!milestone) throw new Error(`Unknown milestone: ${id}`);
  return milestone;
}

export function getArchetypeMilestones(archetypeId: string): Milestone[] {
  return Array.from(milestones.get().values()).filter((m) => m.archetype_id === archetypeId);
}

export function setMilestones(map: ReadonlyMap<string, Milestone>): void {
  milestones.set(map);
}

export function listMilestones(): Milestone[] {
  return Array.from(milestones.get().values());
}

export async function parseMilestoneRow(id: string, raw: unknown): Promise<Milestone> {
  const data = await validateContentRow<Milestone>(
    "archetype_milestones",
    "archetype_milestones.json",
    id,
    raw,
  );
  return { ...data, id };
}

export async function loadMilestones(): Promise<void> {
  const rows = await sql<{ id: string; data: unknown }[]>`
    SELECT id, data FROM archetype_milestones
  `;
  // Build the local map then swap in one synchronous step, so a malformed row fails
  // loud WITHOUT wiping an already-loaded map (mirrors the Python loader's discipline).
  const map = new Map<string, Milestone>();
  for (const row of rows) {
    map.set(row.id, await parseMilestoneRow(row.id, row.data));
  }
  milestones.set(map);
  console.log(`Loaded ${map.size} archetype milestones`);
}
