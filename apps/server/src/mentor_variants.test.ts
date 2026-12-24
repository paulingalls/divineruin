import { test, expect, describe, afterAll } from "bun:test";
import {
  parseMentorVariantRow,
  getMentorVariant,
  getVariant,
  getVariantsForAbility,
  setMentorVariants,
} from "./mentor_variants.ts";
import type { MentorVariant } from "@divineruin/shared";

const ROW = {
  id: "warrior_cleaving_blow_dravik",
  ability_id: "warrior_cleaving_blow",
  mentor_id: "guildmaster_torin",
  cost: { stamina: 3, focus: 0, scaling: null },
  effect: "Hits up to 2 adjacent enemies; +1 damage each.",
  narration_cue: "A wide Dravik arc — brutal and fast.",
  cultural_attribution: "Dravik Clans technique",
};

function variant(id: string, abilityId = "warrior_cleaving_blow"): Promise<MentorVariant> {
  return parseMentorVariantRow(id, { ...ROW, ability_id: abilityId });
}

describe("parseMentorVariantRow — fail-loud validation", () => {
  test("rejects a non-object row", () => {
    expect(parseMentorVariantRow("x", null)).rejects.toThrow(/mentor_variants\.json: x: \/:/);
    expect(parseMentorVariantRow("x", [])).rejects.toThrow(/mentor_variants\.json: x: \/:/);
  });

  test("rejects a missing cultural_attribution", () => {
    const { cultural_attribution: _omit, ...rest } = ROW;
    expect(parseMentorVariantRow("x", rest)).rejects.toThrow(
      /mentor_variants\.json: x: \/cultural_attribution/,
    );
  });

  test("rejects a missing ability_id", () => {
    const { ability_id: _omit, ...rest } = ROW;
    expect(parseMentorVariantRow("x", rest)).rejects.toThrow(
      /mentor_variants\.json: x: \/ability_id/,
    );
  });

  test("rejects a non-integer cost.stamina (parity with the Python int requirement)", () => {
    expect(
      parseMentorVariantRow("x", { ...ROW, cost: { stamina: 2.5, focus: 0, scaling: null } }),
    ).rejects.toThrow(/mentor_variants\.json: x: \/cost\/stamina/);
  });
});

describe("mentor_variants accessors", () => {
  afterAll(() => setMentorVariants(new Map()));

  test("getMentorVariant round-trips and is fail-loud on unknown", async () => {
    setMentorVariants(
      new Map([["warrior_cleaving_blow_dravik", await variant("warrior_cleaving_blow_dravik")]]),
    );
    expect(getMentorVariant("warrior_cleaving_blow_dravik").mentor_id).toBe("guildmaster_torin");
    expect(() => getMentorVariant("no_such_variant")).toThrow(/no_such_variant/);
  });

  test("getVariant resolves the (ability, variant) pair and fails loud on mismatch", async () => {
    setMentorVariants(
      new Map([["warrior_cleaving_blow_dravik", await variant("warrior_cleaving_blow_dravik")]]),
    );
    expect(
      getVariant("warrior_cleaving_blow", "warrior_cleaving_blow_dravik").cultural_attribution,
    ).toBe("Dravik Clans technique");
    expect(() => getVariant("guardian_taunt", "warrior_cleaving_blow_dravik")).toThrow(
      /warrior_cleaving_blow_dravik/,
    );
  });

  test("getVariantsForAbility groups by ability and returns [] for unknown", async () => {
    setMentorVariants(
      new Map([
        ["warrior_cleaving_blow_dravik", await variant("warrior_cleaving_blow_dravik")],
        ["warrior_cleaving_blow_keldaran", await variant("warrior_cleaving_blow_keldaran")],
        [
          "guardian_taunt_thornwarden",
          await variant("guardian_taunt_thornwarden", "guardian_taunt"),
        ],
      ]),
    );
    expect(
      getVariantsForAbility("warrior_cleaving_blow")
        .map((v) => v.id)
        .sort(),
    ).toEqual(["warrior_cleaving_blow_dravik", "warrior_cleaving_blow_keldaran"]);
    expect(getVariantsForAbility("unknown_ability")).toEqual([]);
  });
});
