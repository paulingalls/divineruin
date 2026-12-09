import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import { test, expect, describe, afterAll, beforeAll } from "bun:test";
import { parseAbilityRow, getAbility, getArchetypeAbilities, setAbilities } from "./abilities.ts";
import { parseSpellRow, setSpells } from "./spells.ts";
import type { Ability, Spell } from "@divineruin/shared";

const ABILITIES_PATH = packFile("archetype_abilities.json");
const SPELLS_PATH = packFile("spells.json");

// parseAbilityRow composes the 11 spell-backed caster CORE rows from the spell catalog
// (getSpell is fail-loud), so the catalog MUST be loaded before any row is parsed — exactly
// the loadSpells-before-loadAbilities startup order (index.ts). Load the real catalog once.
beforeAll(async () => {
  const raw: unknown = await Bun.file(SPELLS_PATH).json();
  if (!Array.isArray(raw)) throw new Error("spells.json is not an array");
  const map = new Map<string, Spell>();
  for (const row of raw as Record<string, unknown>[]) {
    map.set(row.id as string, await parseSpellRow(row.id as string, row));
  }
  setSpells(map);
});

const ABILITY_COUNT = 145;
const ARCHETYPE_COUNT = 18;

async function loadAbilitiesJson(): Promise<Record<string, unknown>[]> {
  const raw: unknown = await Bun.file(ABILITIES_PATH).json();
  if (!Array.isArray(raw)) throw new Error("archetype_abilities.json is not an array");
  return raw as Record<string, unknown>[];
}

describe("archetype_abilities.json — parseAbilityRow conformance", () => {
  test(`exactly ${ABILITY_COUNT} entries`, async () => {
    const rows = await loadAbilitiesJson();
    expect(rows).toHaveLength(ABILITY_COUNT);
  });

  test("martial elective conditions and stamina costs come from the catalog", async () => {
    const rows = await loadAbilitiesJson();
    const load = (id: string) =>
      parseAbilityRow(
        id,
        rows.find((row) => row.id === id),
      );
    const stance = await load("warrior_iron_stance");
    expect(stance.applies_condition).toBe("iron_stance");
    expect(stance.level_requirement).toBe(8);
    expect(stance.cost.stamina).toBe(3);
    expect(stance.save).toBeUndefined();
    expect(stance.dc_attribute).toBeUndefined();
    expect(await load("rogue_smoke_bomb")).toMatchObject({
      id: "rogue_smoke_bomb",
      archetype_id: "rogue",
      ability_type: "elective",
      level_requirement: 4,
      cost: { stamina: 3, focus: 0 },
      effect:
        "Throw a fixed 10-foot-radius smoke cloud at your position. Attacks with either endpoint inside have disadvantage until the next round starts.",
    });
    expect(await load("rogue_shadow_step")).toMatchObject({
      level_requirement: 8,
      cost: { stamina: 4, focus: 0 },
      effect:
        "Move up to your speed using normal movement rules. End within 5 feet of a wall segment or standing structure, or inside smoke. You provoke no opportunity attacks and finish concealed.",
    });
    const trick = await load("rogue_dirty_trick");
    expect(trick.applies_condition).toBe("shaken");
    expect(trick.save).toBeUndefined();
    expect(trick.dc_attribute).toBeUndefined();
    expect(trick.cost.stamina).toBe(2);
    expect((await load("warrior_precision_strike")).cost.stamina).toBe(3);
    expect((await load("warrior_reckless_assault")).cost.stamina).toBe(2);
    for (const [id, level, stamina] of [
      ["warrior_cleaving_blow", 4, 4],
      ["warrior_whirlwind", 8, 5],
    ] as const) {
      expect(await load(id)).toMatchObject({
        id,
        archetype_id: "warrior",
        ability_type: "elective",
        level_requirement: level,
        cost: { stamina, focus: 0 },
      });
    }
  });

  test("a spell-backed core row composes its Focus cost from the catalog and keeps its own content", async () => {
    // mage_arcane_bolt drops its authored `cost` and carries spell_id; the Focus cost — the
    // one cast number shared with the cast path — composes from the catalog spell arcane_bolt
    // so it can't drift. effect/level/narration stay per-archetype on the row. Mirrors the
    // Python _resolve_cost behavior (apps/agent/abilities.py).
    const abilityRows = await loadAbilitiesJson();
    const bolt = abilityRows.find((r) => r.id === "mage_arcane_bolt");
    expect(bolt).toBeDefined();
    const parsed = await parseAbilityRow("mage_arcane_bolt", bolt!);

    const spellRaw: unknown = await Bun.file(SPELLS_PATH).json();
    const arcaneBolt = (spellRaw as Record<string, unknown>[]).find((s) => s.id === "arcane_bolt");
    expect(arcaneBolt).toBeDefined();
    const spell = await parseSpellRow("arcane_bolt", arcaneBolt!);

    expect(parsed.spell_id).toBe("arcane_bolt");
    expect(parsed.cost).toEqual({ stamina: 0, focus: spell.focus_cost, scaling: null });
    expect(parsed.effect).toBe(bolt!.effect as string);
    expect(parsed.level_requirement).toBe(bolt!.level_requirement as number);
    expect(parsed.narration_cue).toBe(bolt!.narration_cue as string);
  });

  test("a pool-cost ability keeps cost{0,0} with the rule in scaling", async () => {
    // paladin_lay_on_hands: real cost is a 5xlevel HP pool, carried in scaling free-text.
    // The request_ability_activation gate (story-004) must special-case this rather than
    // read cost{0,0} as free (concern 7b34ebf86b57).
    const rows = await loadAbilitiesJson();
    const lay = rows.find((r) => r.id === "paladin_lay_on_hands");
    expect(lay).toBeDefined();
    const parsed = await parseAbilityRow("paladin_lay_on_hands", lay!);
    expect(parsed.cost.stamina).toBe(0);
    expect(parsed.cost.focus).toBe(0);
    expect(parsed.cost.scaling).not.toBeNull();
  });
});

describe("abilities accessors — loadAbilities consumer chain", () => {
  async function loadParsedMap(): Promise<Map<string, Ability>> {
    const rows = await loadAbilitiesJson();
    const map = new Map<string, Ability>();
    for (const row of rows) map.set(row.id as string, await parseAbilityRow(row.id as string, row));
    return map;
  }

  // abilities.ts is a process-shared cached module in Bun. Restore the default empty
  // registry so later tests see startup state, not this catalog.
  afterAll(() => setAbilities(new Map()));

  test("getArchetypeAbilities is non-empty for all 18 archetypes", async () => {
    const map = await loadParsedMap();
    setAbilities(map);
    const archetypeIds = new Set(Array.from(map.values()).map((a) => a.archetype_id));
    expect(archetypeIds.size).toBe(ARCHETYPE_COUNT);
    for (const id of archetypeIds) {
      expect(getArchetypeAbilities(id).length, `${id} has no abilities`).toBeGreaterThan(0);
    }
  });

  test("getAbility returns a loaded ability by id", async () => {
    setAbilities(await loadParsedMap());
    const lay = getAbility("paladin_lay_on_hands");
    expect(lay.archetype_id).toBe("paladin");
    expect(lay.name).toBe("Lay on Hands");
  });

  test("getAbility is fail-loud on an unknown id", async () => {
    setAbilities(await loadParsedMap());
    expect(() => getAbility("no_such_ability_xyz")).toThrow(/no_such_ability_xyz/);
  });

  test("getArchetypeAbilities returns an empty list for an unknown archetype", async () => {
    setAbilities(await loadParsedMap());
    expect(getArchetypeAbilities("no_such_archetype_xyz")).toEqual([]);
  });
});

describe("parseAbilityRow — fail-loud validation", () => {
  const base = {
    id: "test_ability",
    archetype_id: "warrior",
    name: "Test Ability",
    ability_type: "core",
    level_requirement: 1,
    cost: { stamina: 2, focus: 0, scaling: null },
    effect: "Does a thing.",
    narration_cue: "A thing happens.",
  };

  test("rejects a non-object row", () => {
    expect(parseAbilityRow("x", null)).rejects.toThrow(/archetype_abilities\.json: x: \/:/);
    expect(parseAbilityRow("x", [])).rejects.toThrow(/archetype_abilities\.json: x: \/:/);
  });

  test("rejects an ability_type outside the closed set", () => {
    expect(parseAbilityRow("x", { ...base, ability_type: "passive" })).rejects.toThrow(
      /archetype_abilities\.json: x: \/ability_type/,
    );
  });

  test("rejects a missing cost block", () => {
    const { cost: _omit, ...noCost } = base;
    expect(parseAbilityRow("x", noCost)).rejects.toThrow(/archetype_abilities\.json: x: \/cost/);
  });

  test("rejects a non-numeric cost.stamina", () => {
    expect(
      parseAbilityRow("x", { ...base, cost: { ...base.cost, stamina: "two" } }),
    ).rejects.toThrow(/archetype_abilities\.json: x: \/cost\/stamina/);
  });

  test("rejects a non-numeric cost.focus", () => {
    expect(parseAbilityRow("x", { ...base, cost: { ...base.cost, focus: null } })).rejects.toThrow(
      /archetype_abilities\.json: x: \/cost\/focus/,
    );
  });

  test("rejects a non-integer cost.stamina (parity with the Python int requirement)", () => {
    // Python _parse_cost requires int; a float like 2.5 must fail on the TS side too,
    // so the same shared row can't pass one loader and fail the other (concern f3f1560feb6b).
    expect(parseAbilityRow("x", { ...base, cost: { ...base.cost, stamina: 2.5 } })).rejects.toThrow(
      /archetype_abilities\.json: x: \/cost\/stamina/,
    );
  });

  test("rejects a non-integer level_requirement (parity with the Python int requirement)", () => {
    // Python parse_ability_row requires an int level_requirement; a float like 4.5 must fail
    // on the TS side too, so the same shared row can't pass one loader and fail the other.
    expect(parseAbilityRow("x", { ...base, level_requirement: 4.5 })).rejects.toThrow(
      /archetype_abilities\.json: x: \/level_requirement/,
    );
  });

  test("rejects a cost.scaling that is neither string nor null", () => {
    expect(parseAbilityRow("x", { ...base, cost: { ...base.cost, scaling: 7 } })).rejects.toThrow(
      /archetype_abilities\.json: x: \/cost\/scaling/,
    );
  });

  test("rejects a present-but-non-string spell_id (parity with Python _resolve_cost)", () => {
    // A malformed spell_id must fail loud, not silently fall back to the authored cost —
    // identical failure surface to the Python loader.
    expect(parseAbilityRow("x", { ...base, spell_id: 123 })).rejects.toThrow(
      /archetype_abilities\.json: x: \/spell_id/,
    );
  });

  test("rejects a reaction row missing window", () => {
    expect(parseAbilityRow("x", { ...base, ability_type: "reaction" })).rejects.toThrow(
      /archetype_abilities\.json: x: \/window/,
    );
  });

  test("rejects a reaction row with an unknown window", () => {
    expect(
      parseAbilityRow("x", { ...base, ability_type: "reaction", window: "bogus" }),
    ).rejects.toThrow(/archetype_abilities\.json: x: \/window/);
  });

  test("rejects a window key on a non-reaction row", () => {
    expect(parseAbilityRow("x", { ...base, window: "on_hit" })).rejects.toThrow(
      /archetype_abilities\.json: x: \/window:/,
    );
  });
});
