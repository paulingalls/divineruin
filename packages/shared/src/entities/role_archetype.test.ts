import { packFile } from "../../fixtures/pack-file.ts";
import { test, expect, describe } from "bun:test";
import { DISPOSITION_VALUES, type RoleArchetype } from "./role_archetype";

const catalog = (await Bun.file(packFile("role_archetypes.json")).json()) as RoleArchetype[];

const byId = new Map(catalog.map((a) => [a.id, a]));

const BASE_ARCHETYPES = [
  "blacksmith",
  "innkeeper",
  "healer_temple",
  "scholar_sage",
  "guard",
  "soldier_ashmark",
  "assassin_rogue",
  "mage",
  "priest",
  "fence",
  "stablemaster",
  "shipwright",
];

const MERCHANT_SUBTYPES = [
  "merchant_general_goods",
  "merchant_weapons_armor",
  "merchant_alchemist",
  "merchant_jeweler",
  "merchant_exotic",
  "merchant_traveling",
  "merchant_black_market",
];

const COMBATANTS = ["guard", "soldier_ashmark", "assassin_rogue", "mage", "priest"];
const NON_COMBATANTS = ["scholar_sage", "stablemaster"];

describe("role_archetypes.json — catalog cardinality", () => {
  test("19 rows total (12 base + 7 merchant subtypes)", () => {
    expect(catalog.length).toBe(19);
  });

  test("ids are unique", () => {
    expect(byId.size).toBe(catalog.length);
  });

  test("all 12 base archetype categories are present", () => {
    for (const id of BASE_ARCHETYPES) expect(byId.has(id)).toBe(true);
  });

  test("all 7 merchant subtypes are present", () => {
    for (const id of MERCHANT_SUBTYPES) expect(byId.has(id)).toBe(true);
  });

  // DISPOSITION_VALUES is the cross-package *type* SSOT; the server re-states the same
  // ladder as a runtime array (dispositions.ts DISPOSITION_ORDER) because the barrel is
  // type-only. Pin the literal here so a tier change to DISPOSITION_VALUES that misses
  // dispositions.ts breaks one of the two pins (apps/server/src/dispositions.test.ts
  // pins the same literal against DISPOSITION_ORDER).
  test("DISPOSITION_VALUES is the canonical 5-tier ladder low->high", () => {
    expect([...DISPOSITION_VALUES]).toEqual([
      "hostile",
      "unfriendly",
      "neutral",
      "friendly",
      "trusted",
    ]);
  });
});

describe("role_archetypes.json — row shape", () => {
  // story-014: the VOICES key the DM tags a generated townsfolk's dialogue with. Derived
  // from the row id, so a typo the loaders' shape check accepts still reds here.
  test("every row carries its derived ROLE_<ID> voice_id, all distinct", () => {
    for (const a of catalog) {
      expect(a.voice_id).toBe(`ROLE_${a.id.toUpperCase()}`);
    }
    expect(new Set(catalog.map((a) => a.voice_id)).size).toBe(catalog.length);
  });
});

describe("role_archetypes.json — merchant subtypes are distinct", () => {
  test("merchant price_modifiers span a range (not all identical)", () => {
    const mods = MERCHANT_SUBTYPES.map((id) => byId.get(id)!.price_modifier);
    expect(new Set(mods).size).toBeGreaterThan(1);
  });
});

describe("role_archetypes.json — combat stats", () => {
  test("combat-bearing archetypes have a full combat_stats block", () => {
    for (const id of COMBATANTS) {
      const cs = byId.get(id)!.combat_stats;
      expect(cs).not.toBeNull();
      expect(typeof cs!.hp).toBe("number");
      expect(typeof cs!.ac).toBe("number");
      expect(typeof cs!.level).toBe("number");
      expect(typeof cs!.attributes.strength).toBe("number");
      expect(Array.isArray(cs!.action_pool)).toBe(true);
      expect(cs!.action_pool.length).toBeGreaterThan(0);
    }
  });

  test("pure non-combatants have combat_stats: null", () => {
    for (const id of NON_COMBATANTS) {
      expect(byId.get(id)!.combat_stats).toBeNull();
    }
  });
});
