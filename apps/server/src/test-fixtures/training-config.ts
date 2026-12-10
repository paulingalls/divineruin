import { packFile } from "../../../../packages/shared/fixtures/pack-file.ts";
/**
 * Shared test fixture for training configuration.
 *
 * Loads training_activity_types.json and training_programs.json
 * directly at test setup time, then populates the runtime maps. Keeping the
 * fixture file-driven avoids drift between the content JSON and test data.
 */

import {
  parseActivityTypeRows,
  setTrainingActivityTypes,
  type ActivityTypeConfig,
} from "../training_state_machine.ts";
import {
  parseProgramRows,
  setTrainingPrograms,
  type TrainingProgramConfig,
} from "../activity_templates.ts";

import { parseArchetypeRow, setArchetypes } from "../archetypes.ts";
import { parseSpellCatalog, setSpells } from "../spells.ts";

const ACTIVITY_TYPES_PATH = packFile("training_activity_types.json");
const PROGRAMS_PATH = packFile("training_programs.json");

let cachedActivityTypes: ReadonlyMap<string, ActivityTypeConfig> | null = null;
let cachedPrograms: ReadonlyMap<string, TrainingProgramConfig> | null = null;

async function loadFixtureData(): Promise<void> {
  if (cachedActivityTypes && cachedPrograms) return;

  const rawTypes = (await Bun.file(ACTIVITY_TYPES_PATH).json()) as Record<string, unknown>[];
  cachedActivityTypes = await parseActivityTypeRows(
    rawTypes.map((data) => ({ id: data.id as string, data })),
  );

  const rawPrograms = (await Bun.file(PROGRAMS_PATH).json()) as Record<string, unknown>[];
  cachedPrograms = await parseProgramRows(
    rawPrograms.map((data) => ({ id: data.id as string, data })),
  );
}

// Preload at module import so setupTrainingConfigFixture can stay sync
await loadFixtureData();

export function setupTrainingConfigFixture(): void {
  if (!cachedActivityTypes || !cachedPrograms) {
    throw new Error("Training fixture data not loaded");
  }
  setTrainingActivityTypes(cachedActivityTypes);
  setTrainingPrograms(cachedPrograms);
}

const spellsPath = packFile("spells.json");
const archetypesPath = packFile("archetypes.json");
const spellRows = (await Bun.file(spellsPath).json()) as Record<string, unknown>[];
const archetypeRows = (await Bun.file(archetypesPath).json()) as Record<string, unknown>[];

export async function setupTrainingSpellCatalogs(): Promise<void> {
  setSpells(await parseSpellCatalog(spellRows.map((data) => ({ id: String(data.id), data }))));
  setArchetypes(
    new Map(
      await Promise.all(
        archetypeRows.map(async (row) => {
          const id = row.id as string;
          return [id, await parseArchetypeRow(id, row)] as const;
        }),
      ),
    ),
  );
}
