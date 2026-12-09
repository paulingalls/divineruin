import { packFile } from "../../fixtures/pack-file.ts";
import { test, expect, describe } from "bun:test";
import type { Npc } from "./npc";

const npcs = (await Bun.file(packFile("npcs.json")).json()) as Npc[];

const rawNpcs = npcs as unknown as Array<Record<string, unknown>>;

describe("npcs.json — age schema (story-006)", () => {
  test("no NPC carries the retired age_range field", () => {
    for (const n of npcs) {
      expect((n as { age_range?: unknown }).age_range).toBeUndefined();
    }
  });

  test("every NPC has a freeform, non-empty age string (no data loss)", () => {
    for (const n of npcs) {
      expect(typeof n.age).toBe("string");
      expect((n.age ?? "").length).toBeGreaterThan(0);
    }
  });

  test("age preserves narrative flavor an enum could not hold", () => {
    const ages = npcs.map((n) => n.age);
    // The load-bearing dwarf line: species-relative aging the young|middle|elder enum can't encode.
    expect(ages).toContain("late 100s (middle-aged for a dwarf)");
    // At least one NPC's age reads as appearance-vs-true-age narrative, not a single enum bucket.
    expect(ages.some((a) => (a ?? "").startsWith("appears"))).toBe(true);
  });
});

describe("npcs.json — portrait schema", () => {
  test("voice tags are unique so one NPC cannot replace another's portrait", () => {
    const voiceIds = npcs.map((npc) => npc.voice_id);
    expect(new Set(voiceIds).size).toBe(voiceIds.length);
  });

  test("exactly 13 NPC portrait files exist", () => {
    const portraitRows = rawNpcs.filter((npc) => "portrait" in npc);
    expect(portraitRows).toHaveLength(13);

    const repoRoot = new URL("../../../../", import.meta.url).pathname;
    const portraitPaths = new Set(
      new Bun.Glob("assets/images/npc_*.png").scanSync({ cwd: repoRoot }),
    );
    expect(portraitPaths.size).toBe(13);

    for (const npc of portraitRows) {
      const portrait = npc.portrait;
      expect(typeof portrait).toBe("string");
      if (typeof portrait !== "string") throw new TypeError("portrait is not a string");
      expect(portrait).toMatch(/^npc_[a-z0-9_]+$/);
      expect(portraitPaths.has(`assets/images/${portrait}.png`)).toBe(true);
    }
  });
});

test("Torin has a public response for each Lost Scout outcome", () => {
  const withReports = npcs.filter((npc) => npc.lost_scout_reports !== undefined);
  expect(withReports.map((npc) => npc.id)).toEqual(["guildmaster_torin"]);
  for (const { lost_scout_reports: reports } of withReports) {
    expect(Object.keys(reports ?? {}).sort()).toEqual(["fled", "fought", "withdrew"]);
    for (const line of Object.values(reports ?? {})) {
      expect(typeof line).toBe("string");
      expect(line.trim().length).toBeGreaterThan(0);
    }
  }
});
