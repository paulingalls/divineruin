import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import { test, expect, describe, beforeEach } from "bun:test";
import {
  getActivityTypeConfig,
  getMidpointDecision,
  setTrainingActivityTypes,
  parseActivityTypeRow,
  parseActivityTypeRows,
  type ActivityTypeConfig,
} from "./training_state_machine.ts";
import { setupTrainingConfigFixture } from "./test-fixtures/training-config.ts";

beforeEach(() => {
  setupTrainingConfigFixture();
});

describe("training config seam", () => {
  test("rejects an unknown spell tier by authored row id", async () => {
    const rows = (await Bun.file(packFile("training_activity_types.json")).json()) as Record<
      string,
      unknown
    >[];
    const standard = rows.find((row) => row.id === "spell_standard")!;
    return expect(
      parseActivityTypeRow("spell_legendary", { ...standard, id: "spell_legendary" }),
    ).rejects.toThrow(/spell_legendary.*\/id/);
  });

  test("an empty authored catalog fails loud", () => {
    return expect(parseActivityTypeRows([])).rejects.toThrow(/produced no rows/);
  });

  test("a duplicate row id fails loud", async () => {
    const rows = (await Bun.file(packFile("training_activity_types.json")).json()) as Record<
      string,
      unknown
    >[];
    const [data] = rows as [Record<string, unknown>];
    const row = { id: data.id as string, data };
    return expect(parseActivityTypeRows([row, row])).rejects.toThrow(/duplicate/);
  });

  test("setTrainingActivityTypes populates the runtime map", () => {
    const fixture: ActivityTypeConfig = {
      id: "technique_base",
      first_half_min_seconds: 14400,
      first_half_max_seconds: 21600,
      second_half_min_seconds: 10800,
      second_half_max_seconds: 18000,
      midpoint_decision: {
        prompt: "test",
        options: [
          { id: "a", label: "A" },
          { id: "b", label: "B" },
        ],
      },
    };
    setTrainingActivityTypes(new Map([["technique_base", fixture]]));

    const result = getActivityTypeConfig("technique_base");
    expect(result?.first_half_min_seconds).toBe(14400);
    expect(result?.midpoint_decision.options).toHaveLength(2);
  });

  test("getActivityTypeConfig returns undefined for unknown types", () => {
    setTrainingActivityTypes(new Map());
    expect(getActivityTypeConfig("nonexistent")).toBeUndefined();
  });
});

describe("getMidpointDecision", () => {
  test("each activity type exposes its authored midpoint choices", async () => {
    const rows = (await Bun.file(packFile("training_activity_types.json")).json()) as {
      id: string;
      midpoint_decision: { prompt: string; options: { id: string; label: string }[] };
    }[];
    const types = [
      "spell_cantrip",
      "spell_minor",
      "spell_standard",
      "spell_major",
      "spell_supreme",
      "recipe_study",
      "technique_base",
      "technique_mentor",
      "technique_mentor_variant",
      "skill_practice",
    ];
    for (const type of types) {
      const decision = getMidpointDecision(type);
      const authored = rows.find((row) => row.id === type)!.midpoint_decision;
      expect(decision).toEqual({
        prompt: authored.prompt,
        options: authored.options.map(({ id, label }) => ({ id, label })),
      });
      expect(decision.prompt.length).toBeGreaterThan(0);
      expect(decision.options).toHaveLength(2);
    }
  });

  test("throws for unknown activity type", () => {
    expect(() => getMidpointDecision("unknown_type")).toThrow("Unknown training activity type");
  });
});
