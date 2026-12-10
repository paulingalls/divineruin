import { shippedPackPendingFile } from "../../../packages/shared/fixtures/pack-file";
shippedPackPendingFile();

import { beforeEach, describe, expect, mock, spyOn, test } from "bun:test";
import {
  dbMockFactory,
  getCapturedQueries,
  makeRequest,
  resetMockDb,
  setQueryStubs,
  trainingStart,
} from "./activities-test-mock.ts";
import {
  getAllTrainingPrograms,
  setTrainingPrograms,
  type TrainingProgramConfig,
} from "./activity_templates.ts";

void mock.module("./db.ts", dbMockFactory);

const { handleCreateActivity } = await import("./activity_create.ts");
const { setupTrainingConfigFixture, setupTrainingSpellCatalogs } =
  await import("./test-fixtures/training-config.ts");

const slotClaim = { match: "claim_activity_slot", result: [{ slot: "training" }] };
const playerMage = { match: "FROM players", result: [{ class: "mage", level: "3" }] };
const knownEmpty = { match: "FROM character_spells", result: [] };

function trainingInserts() {
  return getCapturedQueries().filter((query) =>
    query.sql.includes("INSERT INTO training_activities"),
  );
}

beforeEach(async () => {
  resetMockDb();
  setupTrainingConfigFixture();
  await setupTrainingSpellCatalogs();
});

describe("handleCreateActivity training", () => {
  test("creates ordinary training without a spell field", async () => {
    setQueryStubs([slotClaim, trainingStart]);

    const res = await handleCreateActivity(
      makeRequest("POST", "/api/activities", {
        type: "training",
        parameters: { program_id: "combat_basics" },
      }),
      "player_1",
    );

    expect(res.status).toBe(200);
    const body = (await res.json()) as { activity_id: string; state: string };
    expect(body.activity_id).toStartWith("train_");
    expect(body.state).toBe("running_first_half");
    const data = trainingInserts()[0]!.values[4] as Record<string, unknown>;
    expect(data.spell_id).toBeUndefined();
  });

  test("refuses to insert a built training row with no program name", async () => {
    const programs = getAllTrainingPrograms();
    const corrupted = programs.map((program) => {
      if (program.id !== "combat_basics") return program;
      const { name: _name, ...rest } = program;
      return rest as TrainingProgramConfig;
    });
    setTrainingPrograms(new Map(corrupted.map((program) => [program.id, program])));
    setQueryStubs([slotClaim, trainingStart]);
    const errors = spyOn(console, "error");
    try {
      const response = await handleCreateActivity(
        makeRequest("POST", "/api/activities", {
          type: "training",
          parameters: { program_id: "combat_basics" },
        }),
        "player_1",
      );
      expect(response.status).toBe(500);
      expect(trainingInserts()).toHaveLength(0);
      expect(errors.mock.calls.flat().map(String).join(" ")).toMatch(
        /train_[0-9a-f]+: \/data\/program_name/,
      );
    } finally {
      errors.mockRestore();
      setupTrainingConfigFixture();
    }
  });

  test("rejects unknown training program", async () => {
    const res = await handleCreateActivity(
      makeRequest("POST", "/api/activities", {
        type: "training",
        parameters: { program_id: "underwater_basket_weaving" },
      }),
      "player_1",
    );
    expect(res.status).toBe(400);
    expect(((await res.json()) as { error: string }).error).toContain("Unknown training program");
  });

  test("rejects training without program_id", async () => {
    const res = await handleCreateActivity(
      makeRequest("POST", "/api/activities", { type: "training", parameters: {} }),
      "player_1",
    );
    expect(res.status).toBe(400);
    expect(((await res.json()) as { error: string }).error).toContain("program_id");
  });

  // Both refusals below assert their MESSAGE, not just the 400: an absent spell_id and a
  // non-string one both reach getSpell() and 400 as "Unknown spell", so a status-only
  // assertion passes with the guard deleted (constraint 1).
  test("rejects spell training without spell_id before insert", async () => {
    const res = await handleCreateActivity(
      makeRequest("POST", "/api/activities", {
        type: "training",
        parameters: { program_id: "arcane_study" },
      }),
      "player_1",
    );

    expect(res.status).toBe(400);
    expect(((await res.json()) as { error: string }).error).toContain("spell_id is required");
    expect(trainingInserts()).toHaveLength(0);
  });

  test("rejects a malformed spell_id before insert", async () => {
    setQueryStubs([playerMage, knownEmpty, slotClaim]);
    const res = await handleCreateActivity(
      makeRequest("POST", "/api/activities", {
        type: "training",
        parameters: { program_id: "arcane_study", spell_id: 42 },
      }),
      "player_1",
    );

    expect(res.status).toBe(400);
    expect(((await res.json()) as { error: string }).error).toContain("non-empty string");
    expect(trainingInserts()).toHaveLength(0);
  });

  test("rejects an unknown spell before insert", async () => {
    setQueryStubs([playerMage, knownEmpty, slotClaim]);
    const res = await handleCreateActivity(
      makeRequest("POST", "/api/activities", {
        type: "training",
        parameters: { program_id: "arcane_study", spell_id: "unknown_spell" },
      }),
      "player_1",
    );

    expect(res.status).toBe(400);
    expect(trainingInserts()).toHaveLength(0);
  });

  test("rejects a spell from the wrong tier before insert", async () => {
    setQueryStubs([playerMage, knownEmpty, slotClaim]);
    const res = await handleCreateActivity(
      makeRequest("POST", "/api/activities", {
        type: "training",
        parameters: { program_id: "arcane_study", spell_id: "arcane_fireball" },
      }),
      "player_1",
    );

    expect(res.status).toBe(400);
    expect(trainingInserts()).toHaveLength(0);
  });

  test("rejects an off-source spell before insert", async () => {
    setQueryStubs([{ match: "FROM players", result: [{ class: "cleric", level: "3" }] }]);
    const res = await handleCreateActivity(
      makeRequest("POST", "/api/activities", {
        type: "training",
        parameters: { program_id: "arcane_study", spell_id: "arcane_hold_person" },
      }),
      "player_1",
    );

    expect(res.status).toBe(400);
    expect(trainingInserts()).toHaveLength(0);
  });

  test("rejects spell training when the player class is missing", async () => {
    const res = await handleCreateActivity(
      makeRequest("POST", "/api/activities", {
        type: "training",
        parameters: { program_id: "arcane_study", spell_id: "arcane_hold_person" },
      }),
      "player_1",
    );

    expect(res.status).toBe(400);
    expect(trainingInserts()).toHaveLength(0);
  });

  test("rejects spell training for an unknown player class", async () => {
    setQueryStubs([{ match: "FROM players", result: [{ class: "unknown", level: "3" }] }]);
    const res = await handleCreateActivity(
      makeRequest("POST", "/api/activities", {
        type: "training",
        parameters: { program_id: "arcane_study", spell_id: "arcane_hold_person" },
      }),
      "player_1",
    );

    expect(res.status).toBe(400);
    expect(trainingInserts()).toHaveLength(0);
  });

  test("rejects an already-known spell before insert", async () => {
    setQueryStubs([
      playerMage,
      { match: "FROM character_spells", result: [{ spell_id: "arcane_hold_person" }] },
    ]);
    const res = await handleCreateActivity(
      makeRequest("POST", "/api/activities", {
        type: "training",
        parameters: { program_id: "arcane_study", spell_id: "arcane_hold_person" },
      }),
      "player_1",
    );

    expect(res.status).toBe(400);
    expect(trainingInserts()).toHaveLength(0);
  });

  test("rejects an otherwise valid spell below its tier floor", async () => {
    setQueryStubs([{ match: "FROM players", result: [{ class: "mage", level: "2" }] }, knownEmpty]);
    const res = await handleCreateActivity(
      makeRequest("POST", "/api/activities", {
        type: "training",
        parameters: { program_id: "arcane_study", spell_id: "arcane_hold_person" },
      }),
      "player_1",
    );

    expect(res.status).toBe(400);
    expect(((await res.json()) as { error: string }).error).toContain("not available at level 2");
    expect(trainingInserts()).toHaveLength(0);
  });

  test("persists the studied spell for a valid mage request", async () => {
    setQueryStubs([playerMage, knownEmpty, slotClaim, trainingStart]);
    const res = await handleCreateActivity(
      makeRequest("POST", "/api/activities", {
        type: "training",
        parameters: { program_id: "arcane_study", spell_id: "arcane_hold_person" },
      }),
      "player_1",
    );

    expect(res.status).toBe(200);
    const data = trainingInserts()[0]!.values[4] as Record<string, unknown>;
    expect(data.spell_id).toBe("arcane_hold_person");
  });

  test("rejects a spell_id for non-spell training before insert", async () => {
    const res = await handleCreateActivity(
      makeRequest("POST", "/api/activities", {
        type: "training",
        parameters: { program_id: "combat_basics", spell_id: "arcane_hold_person" },
      }),
      "player_1",
    );

    expect(res.status).toBe(400);
    expect(trainingInserts()).toHaveLength(0);
  });
});
