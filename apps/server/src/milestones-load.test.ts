import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import { test, expect, describe, afterAll } from "bun:test";
import {
  parseMilestoneRow,
  getMilestone,
  getArchetypeMilestones,
  setMilestones,
} from "./milestones.ts";
import type { Milestone } from "@divineruin/shared";

const MILESTONES_PATH = packFile("archetype_milestones.json");

const MILESTONE_COUNT = 72;
const ARCHETYPE_COUNT = 18;

async function loadMilestonesJson(): Promise<Record<string, unknown>[]> {
  const raw: unknown = await Bun.file(MILESTONES_PATH).json();
  if (!Array.isArray(raw)) throw new Error("archetype_milestones.json is not an array");
  return raw as Record<string, unknown>[];
}

describe("archetype_milestones.json — parseMilestoneRow conformance", () => {
  test(`exactly ${MILESTONE_COUNT} entries`, async () => {
    const rows = await loadMilestonesJson();
    expect(rows).toHaveLength(MILESTONE_COUNT);
  });

  test("L10 auto-grants give Extra Attack to the four eligible archetypes", async () => {
    const rows = await loadMilestonesJson();
    const milestones = await Promise.all(
      rows.map((row) => parseMilestoneRow(row.id as string, row)),
    );
    const guardian = milestones.find((row) => row.id === "guardian_power");
    expect(guardian?.kind).toBe("auto_grant");
    expect(guardian?.specialization_options).toHaveLength(0);
    expect(guardian?.grant).toEqual({
      name: "Extra Attack and Shield Mastery",
      effect:
        "Make 2 attacks per round instead of 1. Shield AC +1; Intercept reduces incoming damage by 1d8 before it applies.",
      flag: "extra_attack",
    });
    expect(
      milestones
        .filter((row) => row.level === 10 && row.grant?.flag === "extra_attack")
        .map((row) => row.archetype_id)
        .sort(),
    ).toEqual(["guardian", "paladin", "skirmisher", "warrior"]);
  });
});

describe("milestones accessors — loadMilestones consumer chain", () => {
  async function loadParsedMap(): Promise<Map<string, Milestone>> {
    const rows = await loadMilestonesJson();
    const map = new Map<string, Milestone>();
    for (const row of rows)
      map.set(row.id as string, await parseMilestoneRow(row.id as string, row));
    return map;
  }

  // milestones.ts is a process-shared cached module in Bun. Restore the default empty
  // registry so later tests see startup state, not this catalog.
  afterAll(() => setMilestones(new Map()));

  test("getArchetypeMilestones returns all 4 tiers for all 18 archetypes", async () => {
    const map = await loadParsedMap();
    setMilestones(map);
    const archetypeIds = new Set(Array.from(map.values()).map((m) => m.archetype_id));
    expect(archetypeIds.size).toBe(ARCHETYPE_COUNT);
    for (const id of archetypeIds) {
      const levels = getArchetypeMilestones(id)
        .map((m) => m.level)
        .sort((a, b) => a - b);
      expect(levels, `${id} milestone tiers`).toEqual([5, 10, 15, 20]);
    }
  });

  test("getMilestone returns a loaded milestone by id", async () => {
    setMilestones(await loadParsedMap());
    const fork = getMilestone("oracle_identity");
    expect(fork.archetype_id).toBe("oracle");
    expect(fork.patron_deferred).toBe(false);
    expect(fork.specialization_options).toHaveLength(2);
  });

  test("getMilestone is fail-loud on an unknown id", async () => {
    setMilestones(await loadParsedMap());
    expect(() => getMilestone("no_such_milestone_xyz")).toThrow(/no_such_milestone_xyz/);
  });

  test("getArchetypeMilestones returns an empty list for an unknown archetype", async () => {
    setMilestones(await loadParsedMap());
    expect(getArchetypeMilestones("no_such_archetype_xyz")).toEqual([]);
  });
});

describe("parseMilestoneRow — fail-loud validation", () => {
  const base = {
    id: "test_milestone",
    archetype_id: "warrior",
    tier: "power",
    level: 10,
    kind: "auto_grant",
    patron_deferred: false,
    specialization_options: [],
    grant: { name: "Test Grant", effect: "Does a thing.", flag: null },
    narration_cue: "A thing happens.",
  };

  test("rejects a non-object row", () => {
    expect(parseMilestoneRow("x", null)).rejects.toThrow(/archetype_milestones\.json: x: \/:/);
    expect(parseMilestoneRow("x", [])).rejects.toThrow(/archetype_milestones\.json: x: \/:/);
  });

  test("rejects a tier outside the closed set", () => {
    expect(parseMilestoneRow("x", { ...base, tier: "ascension" })).rejects.toThrow(
      /archetype_milestones\.json: x: \/tier/,
    );
  });

  test("rejects a kind outside the closed set", () => {
    expect(parseMilestoneRow("x", { ...base, kind: "passive_grant" })).rejects.toThrow(
      /archetype_milestones\.json: x: \/kind/,
    );
  });

  test("rejects a non-integer level (parity with the Python int requirement)", () => {
    expect(parseMilestoneRow("x", { ...base, level: 10.5 })).rejects.toThrow(
      /archetype_milestones\.json: x: \/level/,
    );
  });

  test("rejects a malformed grant (missing effect)", () => {
    expect(parseMilestoneRow("x", { ...base, grant: { name: "X", flag: null } })).rejects.toThrow(
      /archetype_milestones\.json: x: \/grant/,
    );
  });

  test("rejects a grant.flag that is neither string nor null", () => {
    expect(
      parseMilestoneRow("x", { ...base, grant: { name: "X", effect: "Y", flag: 7 } }),
    ).rejects.toThrow(/archetype_milestones\.json: x: \/grant\/flag/);
  });

  test("rejects a non-array specialization_options", () => {
    expect(parseMilestoneRow("x", { ...base, specialization_options: {} })).rejects.toThrow(
      /archetype_milestones\.json: x: \/specialization_options/,
    );
  });

  test("rejects a malformed specialization option (missing description)", () => {
    const bad = {
      ...base,
      kind: "specialization_fork",
      level: 5,
      tier: "identity",
      grant: null,
      specialization_options: [{ id: "x_opt", name: "Opt" }],
    };
    expect(parseMilestoneRow("x", bad)).rejects.toThrow(
      /archetype_milestones\.json: x: \/specialization_options/,
    );
  });
});
