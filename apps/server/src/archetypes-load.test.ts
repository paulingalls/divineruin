import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import weaponFixture from "../../../packages/shared/fixtures/weapon_proficiency.json";
import { test, expect, describe, afterAll } from "bun:test";
import {
  parseArchetypeRow,
  getArchetypeChassis,
  listArchetypes,
  setArchetypes,
} from "./archetypes.ts";
import { hasWeaponProficiency, type Archetype, type Item } from "@divineruin/shared";
import { parseItemRow } from "./items.ts";

const ARCHETYPES_PATH = packFile("archetypes.json");

const ARCHETYPE_COUNT = 18;

async function loadArchetypesJson(): Promise<Record<string, unknown>[]> {
  const raw: unknown = await Bun.file(ARCHETYPES_PATH).json();
  if (!Array.isArray(raw)) throw new Error("archetypes.json is not an array");
  return raw as Record<string, unknown>[];
}

describe("archetypes.json — parseArchetypeRow conformance", () => {
  test("exactly 18 entries", async () => {
    const rows = await loadArchetypesJson();
    expect(rows).toHaveLength(ARCHETYPE_COUNT);
  });
});

describe("archetypes accessors — loadArchetypes consumer chain", () => {
  async function loadParsedMap(): Promise<Map<string, Archetype>> {
    const rows = await loadArchetypesJson();
    const map = new Map<string, Archetype>();
    for (const row of rows)
      map.set(row.id as string, await parseArchetypeRow(row.id as string, row));
    return map;
  }

  // archetypes.ts is a process-shared cached module in Bun. Restore the default
  // empty registry so later tests see startup state, not this catalog.
  afterAll(() => setArchetypes(new Map()));

  test("getArchetypeChassis returns a chassis and listArchetypes matches the loaded set", async () => {
    const map = await loadParsedMap();
    setArchetypes(map);
    const warrior = getArchetypeChassis("warrior");
    expect(warrior).toBeDefined();
    expect(warrior!.id).toBe("warrior");
    expect(warrior!.hp.base).toBeGreaterThan(0);
    expect(listArchetypes()).toHaveLength(map.size);
    expect(new Set(listArchetypes().map((a) => a.id))).toEqual(new Set(map.keys()));
  });

  test("getArchetypeChassis returns undefined for an unknown id", async () => {
    setArchetypes(await loadParsedMap());
    expect(getArchetypeChassis("no_such_archetype_xyz")).toBeUndefined();
  });
});

describe("parseArchetypeRow — fail-loud validation", () => {
  const base = {
    id: "test_archetype",
    hp: { base: 10, growth: 4, category: "martial" },
    resource: {
      pattern: "stamina_only",
      stamina_formula: { base: 8, attribute: "constitution", level_divisor: 1 },
      focus_formula: null,
    },
    save_proficiencies: ["strength"],
    armor_proficiencies: ["light"],
    weapon_proficiencies: ["simple"],
    starting_skills: { options: ["athletics", "perception"], num_choices: 1 },
    spell_tier_min_levels: {},
  };

  test("parses an optional magic_source and defaults absent to null (M8 parity)", async () => {
    expect((await parseArchetypeRow("test_archetype", base)).magic_source).toBeNull();
    expect(
      (
        await parseArchetypeRow("x", {
          ...base,
          magic_source: "arcane",
          spell_tier_min_levels: { minor: 1 },
        })
      ).magic_source,
    ).toBe("arcane");
  });

  test("rejects a magic_source outside the closed set (parity with Python)", () => {
    expect(parseArchetypeRow("x", { ...base, magic_source: "shadow" })).rejects.toThrow(
      /archetypes\.json: x: \/magic_source/,
    );
  });

  test("requires and validates caster spell tier floors", async () => {
    const caster = {
      ...base,
      magic_source: "arcane",
      spell_tier_min_levels: { minor: 1 },
    };
    expect((await parseArchetypeRow("x", caster)).spell_tier_min_levels).toEqual({ minor: 1 });
    const { spell_tier_min_levels: _omit, ...missing } = caster;
    expect(parseArchetypeRow("x", missing)).rejects.toThrow(/spell_tier_min_levels/);
    expect(
      parseArchetypeRow("x", { ...caster, spell_tier_min_levels: { legendary: 1 } }),
    ).rejects.toThrow(/spell_tier_min_levels/);
    for (const floor of [true, 1.5, 0, 21]) {
      expect(
        parseArchetypeRow("x", { ...caster, spell_tier_min_levels: { minor: floor } }),
      ).rejects.toThrow(/spell_tier_min_levels/);
    }
    expect(parseArchetypeRow("x", { ...caster, spell_tier_min_levels: {} })).rejects.toThrow(
      /spell_tier_min_levels/,
    );
    expect(
      parseArchetypeRow("x", { ...base, spell_tier_min_levels: { minor: 1 } }),
    ).rejects.toThrow(/spell_tier_min_levels/);
  });

  test("rejects a non-object row", () => {
    expect(parseArchetypeRow("x", null)).rejects.toThrow(/archetypes\.json: x: \/:/);
    expect(parseArchetypeRow("x", [])).rejects.toThrow(/archetypes\.json: x: \/:/);
  });

  test("rejects a missing hp block", () => {
    const { hp: _omit, ...noHp } = base;
    expect(parseArchetypeRow("x", noHp)).rejects.toThrow(/archetypes\.json: x: \/hp/);
  });

  test("rejects a non-numeric hp.base", () => {
    expect(parseArchetypeRow("x", { ...base, hp: { ...base.hp, base: "ten" } })).rejects.toThrow(
      /archetypes\.json: x: \/hp\/base/,
    );
  });

  test("rejects a resource.pattern outside the closed set", () => {
    expect(
      parseArchetypeRow("x", { ...base, resource: { ...base.resource, pattern: "mana_only" } }),
    ).rejects.toThrow(/archetypes\.json: x: \/resource\/pattern/);
  });

  test("rejects a malformed formula (non-object, non-null)", () => {
    expect(
      parseArchetypeRow("x", {
        ...base,
        resource: { ...base.resource, stamina_formula: 7 },
      }),
    ).rejects.toThrow(/archetypes\.json: x: \/resource\/stamina_formula/);
  });

  test("rejects a formula missing a numeric base", () => {
    expect(
      parseArchetypeRow("x", {
        ...base,
        resource: {
          ...base.resource,
          stamina_formula: { attribute: "constitution", level_divisor: 1 },
        },
      }),
    ).rejects.toThrow(/archetypes\.json: x: \/resource\/stamina_formula\/base/);
  });

  test("rejects a formula with a non-string attribute", () => {
    expect(
      parseArchetypeRow("x", {
        ...base,
        resource: {
          ...base.resource,
          stamina_formula: { base: 8, attribute: 42, level_divisor: 1 },
        },
      }),
    ).rejects.toThrow(/archetypes\.json: x: \/resource\/stamina_formula\/attribute/);
  });

  test("rejects non-array proficiencies", () => {
    expect(parseArchetypeRow("x", { ...base, save_proficiencies: "strength" })).rejects.toThrow(
      /archetypes\.json: x: \/save_proficiencies/,
    );
  });

  test("rejects a missing starting_skills block", () => {
    const { starting_skills: _omit, ...noSkills } = base;
    expect(parseArchetypeRow("x", noSkills)).rejects.toThrow(
      /archetypes\.json: x: \/starting_skills/,
    );
  });

  test("rejects a non-numeric num_choices", () => {
    expect(
      parseArchetypeRow("x", {
        ...base,
        starting_skills: { options: ["athletics"], num_choices: "two" },
      }),
    ).rejects.toThrow(/archetypes\.json: x: \/starting_skills\/num_choices/);
  });
});

test.each(
  Object.entries(weaponFixture.malformed_proficiencies).filter(
    ([name]) => name !== "unknown" && name !== "valid_then_unknown",
  ),
)("refuses proficiency mutation %s", async (_, mutation) => {
  const origin = (await loadArchetypesJson()).find((row) => row.id === "warrior")!;
  const row: Record<string, unknown> = { ...origin, ...mutation.set };
  for (const key of mutation.delete) delete row[key];
  expect(parseArchetypeRow("bad_archetype", row)).rejects.toThrow(
    "archetypes.json: bad_archetype: /weapon_proficiencies",
  );
});

function weaponForProficiency(item: Item) {
  const { weapon_category, weapon_range, weapon_kind, properties } = item;
  if (!weapon_category || !weapon_range || !weapon_kind) {
    throw new Error(`Missing parsed weapon profile for ${item.id}`);
  }
  return { weapon_category, weapon_range, weapon_kind, properties };
}

test("parsed archetypes and weapons match the complete proficiency table", async () => {
  const rows = await loadArchetypesJson();
  const raw: unknown = await Bun.file(packFile("items.json")).json();
  if (!Array.isArray(raw)) throw new Error("items.json is not an array");
  const items = raw as Record<string, unknown>[];
  const weapons = items.filter((row) => row.type === "weapon");
  expect(rows.map((row) => row.id).toSorted()).toEqual(
    Object.keys(weaponFixture.proficiency).toSorted(),
  );
  const weaponIds = weapons.map((row) => row.id as string).toSorted();
  expect(weaponIds).toEqual(Object.keys(weaponFixture.profiles).toSorted());
  const parsedWeapons = await Promise.all(
    weapons.map(
      async (row) =>
        [
          row.id as keyof typeof weaponFixture.profiles,
          weaponForProficiency(await parseItemRow(row.id as string, row)),
        ] as const,
    ),
  );
  for (const row of rows) {
    const id = row.id as keyof typeof weaponFixture.proficiency;
    const { weapon_proficiencies } = await parseArchetypeRow(id, row);
    const expected = weaponFixture.proficiency[id];
    expect(Object.keys(expected).toSorted()).toEqual(weaponIds);
    for (const [weaponId, weapon] of parsedWeapons) {
      expect(hasWeaponProficiency(weapon_proficiencies, weapon), `${id}/${weaponId}`).toBe(
        expected[weaponId],
      );
    }
  }
});

test.each(weaponFixture.token_cases)(
  "matches $token with $weapon ($expected)",
  async ({ token, weapon, expected }) => {
    const origin = (await loadArchetypesJson())[0]!;
    const { weapon_proficiencies } = await parseArchetypeRow("token_case", {
      ...origin,
      weapon_proficiencies: [token],
    });
    const item = await parseItemRow("test_weapon", {
      id: "test_weapon",
      name: "Test Weapon",
      type: "weapon",
      tier: 1,
      rarity: "common",
      tags: [],
      effects: [],
      weight: 1,
      value_base: 0,
      durability_tier: "standard",
      damage_dice: "1d4",
      ...weapon,
    });
    expect(hasWeaponProficiency(weapon_proficiencies, weaponForProficiency(item))).toBe(expected);
  },
);
