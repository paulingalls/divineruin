import { catalogCell } from "./release-context.ts";
import type { ActivityType } from "@divineruin/shared";
import { sql } from "./db.ts";
import { validateContentRow } from "./content-schema.ts";

export interface ActivityTemplate {
  id: string;
  name: string;
  activity_type: ActivityType;
  duration_min_seconds: number;
  duration_max_seconds: number;
  required_params: string[];
}

/** Training program config, loaded from training_programs table at startup. */
export interface TrainingProgramConfig {
  id: string;
  name: string;
  training_activity_type: import("./training_state_machine.ts").TrainingActivityType;
  stat: string;
  skill?: string;
  dc: number;
  mentor_id: string;
}

export interface ErrandTemplate extends ActivityTemplate {
  activity_type: "companion_errand";
  valid_destinations: string[];
}

// Runtime-loaded training programs (populated by loadTrainingPrograms at startup)
const trainingPrograms = catalogCell<ReadonlyMap<string, TrainingProgramConfig>>(
  "trainingPrograms",
  new Map(),
);

export function getTrainingProgram(id: string): TrainingProgramConfig | undefined {
  return trainingPrograms.get().get(id);
}

export function getAllTrainingPrograms(): TrainingProgramConfig[] {
  return Array.from(trainingPrograms.get().values());
}

export function setTrainingPrograms(map: ReadonlyMap<string, TrainingProgramConfig>): void {
  trainingPrograms.set(map);
}

export async function parseProgramRows(
  rows: readonly { id: string; data: unknown }[],
): Promise<ReadonlyMap<string, TrainingProgramConfig>> {
  if (rows.length === 0) throw new Error("training_programs produced no rows");
  const map = new Map<string, TrainingProgramConfig>();
  for (const { id, data } of rows) {
    if (map.has(id)) throw new Error(`duplicate training_programs row ${id}`);
    const { name, training_activity_type, stat, skill, dc, mentor_id } =
      await validateContentRow<TrainingProgramConfig>(
        "training_programs",
        "training_programs.json",
        id,
        data,
      );
    map.set(id, { id, name, training_activity_type, stat, skill, dc, mentor_id });
  }
  return map;
}

export async function loadTrainingPrograms(): Promise<void> {
  const rows = await sql<{ id: string; data: unknown }[]>`
    SELECT id, data FROM training_programs
  `;
  const map = await parseProgramRows(rows);
  trainingPrograms.set(map);
  console.log(`Loaded ${map.size} training programs`);
}

// Runtime-loaded errand templates (populated by loadErrandTemplates at startup)
const errandTemplates = catalogCell<ReadonlyMap<string, ErrandTemplate>>(
  "errandTemplates",
  new Map(),
);

export function getErrandTemplate(id: string): ErrandTemplate | undefined {
  return errandTemplates.get().get(id);
}

export function getAllErrandTemplates(): ErrandTemplate[] {
  return Array.from(errandTemplates.get().values());
}

export function setErrandTemplates(map: ReadonlyMap<string, ErrandTemplate>): void {
  errandTemplates.set(map);
}

export async function parseErrandRow(id: string, raw: unknown): Promise<ErrandTemplate> {
  const { name, duration_min_seconds, duration_max_seconds, valid_destinations } =
    await validateContentRow<ErrandTemplate>("errand_templates", "errand_templates.json", id, raw);
  return {
    id,
    name,
    duration_min_seconds,
    duration_max_seconds,
    valid_destinations,
    activity_type: "companion_errand",
    required_params: ["destination"],
  };
}

export async function loadErrandTemplates(): Promise<void> {
  const rows = await sql<{ id: string; data: unknown }[]>`
    SELECT id, data FROM errand_templates
  `;
  const map = new Map<string, ErrandTemplate>();
  for (const row of rows) {
    map.set(row.id, await parseErrandRow(row.id, row.data));
  }
  errandTemplates.set(map);
  console.log(`Loaded ${map.size} errand templates`);
}

export const VALID_ACTIVITY_TYPES = new Set(["crafting", "training", "companion_errand"]);
