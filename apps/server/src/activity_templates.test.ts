import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import { beforeEach, describe, expect, mock, test } from "bun:test";
import {
  dbMockFactory,
  emptyMaterialTotals,
  getCapturedQueries,
  makeRequest,
  resetMockDb,
  setQueryStubs,
  spellTierPlayer,
  trainingStart,
} from "./activities-test-mock.ts";
import { setupErrandTemplatesFixture } from "./test-fixtures/errand-templates.ts";
import {
  setupTrainingConfigFixture,
  setupTrainingSpellCatalogs,
} from "./test-fixtures/training-config.ts";
import type { TemplateItem } from "@divineruin/shared";
import type { TrainingProgramConfig } from "./activity_templates.ts";

void mock.module("./db.ts", dbMockFactory);

const { handleGetActivityTemplates } = await import("./activity-templates-api.ts");
const { handleCreateActivity } = await import("./activity_create.ts");
const { getAllTrainingPrograms, getErrandTemplate, parseProgramRows, setTrainingPrograms } =
  await import("./activity_templates.ts");

beforeEach(() => {
  resetMockDb();
  setQueryStubs([emptyMaterialTotals]);
  setupErrandTemplatesFixture();
  setupTrainingConfigFixture();
});

async function getTrainingItems(): Promise<TemplateItem[]> {
  const response = await handleGetActivityTemplates("player_1");
  const payload = (await response.json()) as {
    groups: { type: string; items: TemplateItem[] }[];
  };
  const training = payload.groups.find((group) => group.type === "training");

  expect(training).toBeDefined();
  return training!.items;
}

describe("training program catalog", () => {
  const programRows = async () =>
    ((await Bun.file(packFile("training_programs.json")).json()) as Record<string, unknown>[]).map(
      (data) => ({ id: data.id as string, data }),
    );

  test("an empty authored catalog fails loud", () => {
    return expect(parseProgramRows([])).rejects.toThrow(/training_programs produced no rows/);
  });

  test("a duplicate row id fails loud", async () => {
    const [first] = await programRows();
    return expect(parseProgramRows([first!, first!])).rejects.toThrow(/duplicate/);
  });
});

test("a render failure is a 500, never a successful empty HUD", async () => {
  setTrainingPrograms(
    new Map([
      [
        "broken_program",
        {
          id: "broken_program",
          name: "Broken Program",
          training_activity_type: "recipe_unpublished",
          stat: "intelligence",
          dc: 10,
          mentor_id: "mentor_missing",
        } as unknown as TrainingProgramConfig,
      ],
    ]),
  );

  const response = await handleGetActivityTemplates("player_1");
  const payload = (await response.json()) as Record<string, unknown>;

  expect(response.status).toBe(500);
  expect(payload).toEqual({ error: "Internal server error" });
  expect(payload).not.toHaveProperty("groups");
});

test("an in-flight spell cycle stays visible after its program leaves the catalog", async () => {
  await setupTrainingSpellCatalogs();
  const startTime = "2026-09-17T14:00:00.000Z";
  setQueryStubs([
    {
      match: "FROM players",
      result: [spellTierPlayer("mage", 3, ["standard"], ["arcane"])],
    },
    { match: "claim_activity_slot", result: [{ slot: "training" }] },
    trainingStart,
  ]);
  const response = await handleCreateActivity(
    makeRequest("POST", "/api/activities", {
      type: "training",
      parameters: { program_id: "arcane_study", spell_id: "arcane_hold_person" },
    }),
    "player_1",
  );
  expect(response.status).toBe(200);
  const insert = getCapturedQueries().find((query) =>
    query.sql.includes("INSERT INTO training_activities"),
  );
  expect(insert).toBeDefined();
  const [id, , activity_type, state, data, transition_at] = insert!.values;
  const programs = getAllTrainingPrograms();
  setTrainingPrograms(
    new Map(
      programs
        .filter((program) => program.id !== "arcane_study")
        .map((program) => [program.id, program]),
    ),
  );
  setQueryStubs([
    emptyMaterialTotals,
    {
      match: "FROM training_activities",
      result: [{ id, activity_type, state, data, created_at: startTime, transition_at }],
    },
  ]);

  try {
    const items = await getTrainingItems();
    expect(items.filter((item) => item.active !== null)).toMatchObject([
      {
        id: "arcane_study",
        name: "Arcane Study",
        active: { startTime, resolveAtEstimate: transition_at, isAwaitingDecision: false },
      },
    ]);
  } finally {
    setupTrainingConfigFixture();
  }
});

describe("errand template durations match spec", () => {
  const HOUR = 3600;
  const expected: Record<string, { min: number; max: number }> = {
    scout: { min: 4 * HOUR, max: 8 * HOUR }, // 4-8 hrs
    social: { min: 3 * HOUR, max: 6 * HOUR }, // 3-6 hrs
    fixture_fetch_cord: { min: 4 * HOUR, max: 8 * HOUR },
    relationship: { min: 2 * HOUR, max: 4 * HOUR }, // 2-4 hrs
  };

  for (const [type, { min, max }] of Object.entries(expected)) {
    test(`${type} duration is ${min / HOUR}-${max / HOUR}h`, () => {
      const template = getErrandTemplate(type);
      expect(template).toBeDefined();
      expect(template!.duration_min_seconds).toBe(min);
      expect(template!.duration_max_seconds).toBe(max);
    });
  }
});
