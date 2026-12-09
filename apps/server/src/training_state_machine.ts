/**
 * Training cycle state machine — first-half init only.
 *
 * Config (duration ranges + midpoint decisions) is loaded from the
 * training_activity_types table at startup via loadTrainingActivityTypes().
 * The Python async worker handles midpoint and completion transitions;
 * the TS server only needs first-half init and decision option display.
 *
 * Uses `transition_at` (not `decision_at`) to match db_training.py query convention.
 */

import { validateContentRow } from "./content-schema.ts";
import { sql } from "./db.ts";
import type { SpellTier } from "@divineruin/shared";

export type TrainingActivityType =
  | `spell_${SpellTier}`
  | "recipe_study"
  | "technique_base"
  | "technique_mentor"
  | "technique_mentor_variant"
  | "skill_practice";

export interface MidpointOption {
  id: string;
  label: string;
}

export interface MidpointDecision {
  prompt: string;
  options: MidpointOption[];
}

export interface ActivityTypeConfig {
  id: string;
  first_half_min_seconds: number;
  first_half_max_seconds: number;
  second_half_min_seconds: number;
  second_half_max_seconds: number;
  midpoint_decision: MidpointDecision;
}

export interface TrainingCycleInit {
  state: "running_first_half";
  first_half_seconds: number;
  transition_at: string; // ISO 8601
}

// Runtime-loaded config (populated by loadTrainingActivityTypes at startup)
let activityTypes: ReadonlyMap<string, ActivityTypeConfig> = new Map();

export function getActivityTypeConfig(id: string): ActivityTypeConfig | undefined {
  return activityTypes.get(id);
}

export function setTrainingActivityTypes(map: ReadonlyMap<string, ActivityTypeConfig>): void {
  activityTypes = map;
}

export async function parseActivityTypeRow(id: string, raw: unknown): Promise<ActivityTypeConfig> {
  const data = await validateContentRow<ActivityTypeConfig>(
    "training_activity_types",
    "training_activity_types.json",
    id,
    raw,
  );
  const {
    first_half_min_seconds,
    first_half_max_seconds,
    second_half_min_seconds,
    second_half_max_seconds,
    midpoint_decision,
  } = data;
  return {
    id,
    first_half_min_seconds,
    first_half_max_seconds,
    second_half_min_seconds,
    second_half_max_seconds,
    midpoint_decision: {
      prompt: midpoint_decision.prompt,
      options: midpoint_decision.options.map(({ id, label }) => ({ id, label })),
    },
  };
}

export async function parseActivityTypeRows(
  rows: readonly { id: string; data: unknown }[],
): Promise<ReadonlyMap<string, ActivityTypeConfig>> {
  if (rows.length === 0) throw new Error("training_activity_types produced no rows");
  const map = new Map<string, ActivityTypeConfig>();
  for (const row of rows) {
    if (map.has(row.id)) throw new Error(`duplicate training_activity_types row ${row.id}`);
    map.set(row.id, await parseActivityTypeRow(row.id, row.data));
  }
  return map;
}

export async function loadTrainingActivityTypes(): Promise<
  ReadonlyMap<string, ActivityTypeConfig>
> {
  const rows = await sql<{ id: string; data: unknown }[]>`
    SELECT id, data FROM training_activity_types
  `;
  const map = await parseActivityTypeRows(rows);
  activityTypes = map;
  console.log(`Loaded ${map.size} training activity types`);
  return map;
}

export function getMidpointDecision(activityType: string): MidpointDecision {
  const config = activityTypes.get(activityType);
  if (!config) {
    throw new Error(`Unknown training activity type: ${activityType}`);
  }
  return config.midpoint_decision;
}

export function startTrainingCycle(activityType: string, startTime: Date): TrainingCycleInit {
  const config = activityTypes.get(activityType);
  if (!config) {
    throw new Error(`Unknown training activity type: ${activityType}`);
  }

  const firstHalf =
    Math.floor(
      Math.random() * (config.first_half_max_seconds - config.first_half_min_seconds + 1),
    ) + config.first_half_min_seconds;
  const transitionAt = new Date(startTime.getTime() + firstHalf * 1000);

  return {
    state: "running_first_half",
    first_half_seconds: firstHalf,
    transition_at: transitionAt.toISOString(),
  };
}
