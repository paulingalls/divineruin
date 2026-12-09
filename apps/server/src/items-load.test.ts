import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import weaponFixture from "../../../packages/shared/fixtures/weapon_proficiency.json";
import { test, expect, describe, afterAll } from "bun:test";
import { parseItemRow, getItem, listItems, setItems } from "./items.ts";
import { TRACKED_IMAGE_DIR } from "./image-dir.ts";
import type { Item, ItemArtTemplate } from "@divineruin/shared";

const ITEMS_PATH = packFile("items.json");

const MIN_ITEM_COUNT = 85;

async function loadItemsJson(): Promise<Record<string, unknown>[]> {
  const raw: unknown = await Bun.file(ITEMS_PATH).json();
  if (!Array.isArray(raw)) throw new Error("items.json is not an array");
  return raw as Record<string, unknown>[];
}

describe("items.json — parseItemRow conformance", () => {
  test("every entry parses and retains its authored art and tracked image", async () => {
    const items = await loadItemsJson();
    expect(items.length).toBeGreaterThanOrEqual(MIN_ITEM_COUNT);
    let assigned = 0;
    const unassigned: string[] = [];
    for (const item of items) {
      const id = typeof item.id === "string" ? item.id : "<no-id>";
      const parsed = parseItemRow(id, item);
      const art = item.art_template as ItemArtTemplate | undefined;
      expect(parsed.art_template, id).toEqual(art);
      if (!art) continue;
      if (art.asset_id) {
        expect(await Bun.file(`${TRACKED_IMAGE_DIR}/${art.asset_id}.png`).exists(), id).toBe(true);
        assigned++;
      } else {
        unassigned.push(id);
      }
    }
    expect(assigned).toBe(21);
    expect(unassigned).toEqual(["greyvale_veil_fragment"]);
  });

  test("every authored healing item preserves its amount", async () => {
    const rows = await loadItemsJson();
    const seen = new Set<string>();
    for (const row of rows) {
      const id = row.id as string;
      const effects = row.effects as { type: string; amount?: string }[];
      if (effects.some((effect) => effect.type === "heal")) {
        seen.add(id);
        expect(parseItemRow(id, row).effects).toEqual(effects);
      }
    }
    for (const id of [
      "healing_potion",
      "healing_potion_minor",
      "healing_potion_standard",
      "healing_potion_greater",
      "healing_salve",
      "healing_poultice",
      "restoration_salve",
      "goodberry",
    ])
      expect(seen.has(id)).toBe(true);
  });

  test("the veil fragment carries quest-only metadata and zero value", async () => {
    const rows = await loadItemsJson();
    const row = rows.find((r) => r.id === "greyvale_veil_fragment");
    expect(row).toBeDefined();
    const item = parseItemRow("greyvale_veil_fragment", row!);
    expect(item.type).toBe("quest_item");
    expect(item.tags).toContain("quest");
    expect(item.value_base).toBe(0);
    expect(item.quest_only).toBe(true);
  });

  test("parsed items round-trip their id and core fields", async () => {
    const items = await loadItemsJson();
    const sample = items.find((i) => i.id === "shortsword_basic");
    expect(sample).toBeDefined();
    const parsed = parseItemRow(sample!.id as string, sample!);
    expect(parsed.id).toBe("shortsword_basic");
    expect(parsed.type).toBe("weapon");
    expect([1, 2, 3, 4]).toContain(parsed.tier);
  });

  test("first protection slice retains exact structured arrays", async () => {
    const rows = await loadItemsJson();
    const parsed = new Map(
      rows.map((row) => [row.id as string, parseItemRow(row.id as string, row)]),
    );
    expect(parsed.get("cloak_steppe_winds")?.effects[0]?.advantage_vs).toEqual(["prone", "push"]);
    expect(parsed.get("choirs_silence")?.effects[0]?.condition_immunities).toEqual([
      "charmed",
      "frightened",
    ]);
    expect(parsed.get("stillheart")?.effects[0]?.condition_immunities).toEqual(["charmed"]);
    expect(parsed.get("stillheart")?.effects[0]?.save_advantages).toEqual(["wisdom"]);
  });

  test("has 6 Rare + 4 Legendary magic items, each with an audio_cue; Thornridge is quest_only", async () => {
    const items = await loadItemsJson();
    const magic = items
      .map((i) => parseItemRow(i.id as string, i))
      .filter((i) => i.tags.includes("magic"));
    expect(magic.filter((m) => m.rarity === "rare")).toHaveLength(6);
    expect(magic.filter((m) => m.rarity === "legendary")).toHaveLength(4);
    for (const m of magic) {
      expect(
        m.audio_cue,
        `magic item ${m.id} missing audio_cue (audio-first invariant)`,
      ).toBeTruthy();
    }
    const thornridge = magic.find((m) => m.id === "thornridges_stand");
    expect(thornridge?.quest_only).toBe(true);
  });

  test("every weapon has damage_dice, every armor/shield has ac, every equippable has durability_tier", async () => {
    const items = await loadItemsJson();
    const EQUIPPABLE = new Set(["weapon", "armor", "shield", "tool"]);
    for (const item of items) {
      const parsed = parseItemRow(item.id as string, item);
      if (parsed.type === "weapon") {
        expect(parsed.damage_dice, `${parsed.id} weapon missing damage_dice`).toBeDefined();
      }
      if (parsed.type === "armor" || parsed.type === "shield") {
        expect(parsed.ac, `${parsed.id} armor/shield missing ac`).toBeDefined();
      }
      if (EQUIPPABLE.has(parsed.type)) {
        expect(
          parsed.durability_tier,
          `${parsed.id} equippable missing durability_tier`,
        ).toBeDefined();
      }
    }
  });

  test("no effects[] entry duplicates a structured damage_dice/ac (legacy copies stripped)", async () => {
    // Structured damage_dice (weapons) and ac (armor/shield) are the SSOT; a legacy
    // `damage`/`ac_bonus` copy inside effects[] would silently drift (debt 07e23821109d,
    // concern 60ea16c19dfc). A consumable's genuine effect.damage (no damage_dice, e.g.
    // holy_water) is NOT a duplication and is exempt — the invariant only forbids copying
    // a structured field's value into effects[].
    const items = await loadItemsJson();
    const offenders: string[] = [];
    for (const item of items) {
      const parsed = parseItemRow(item.id as string, item);
      const effects = Array.isArray(item.effects)
        ? (item.effects as Record<string, unknown>[])
        : [];
      for (const eff of effects) {
        if ("damage" in eff && parsed.damage_dice !== undefined) {
          offenders.push(`${parsed.id}.effects[].damage`);
        }
        if ("ac_bonus" in eff && parsed.ac !== undefined) {
          offenders.push(`${parsed.id}.effects[].ac_bonus`);
        }
      }
    }
    expect(offenders, `legacy effect copies still present: ${offenders.join(", ")}`).toEqual([]);
  });
});

describe("items accessors — loadItems consumer chain", () => {
  async function loadParsedMap(): Promise<Map<string, Item>> {
    const items = await loadItemsJson();
    const map = new Map<string, Item>();
    for (const item of items) map.set(item.id as string, parseItemRow(item.id as string, item));
    return map;
  }

  // items.ts is a process-shared cached module in Bun (test files run in one
  // process). Restore the default empty registry so a later no-DB test importing
  // getItem/listItems sees the startup state, not this catalog — no order coupling.
  afterAll(() => setItems(new Map()));

  test("getItem returns a populated item and listItems matches the loaded set", async () => {
    const map = await loadParsedMap();
    setItems(map);
    const sword = getItem("shortsword_basic");
    expect(sword).toBeDefined();
    expect(sword!.id).toBe("shortsword_basic");
    expect(sword!.type).toBe("weapon");
    expect(sword!.damage_dice).toBeDefined();
    expect(listItems()).toHaveLength(map.size);
    expect(new Set(listItems().map((i) => i.id))).toEqual(new Set(map.keys()));
  });

  test("getItem returns undefined for an unknown id", async () => {
    setItems(await loadParsedMap());
    expect(getItem("no_such_item_xyz")).toBeUndefined();
  });
});

describe("parseItemRow — fail-loud validation", () => {
  const base = {
    id: "test_item",
    name: "Test Item",
    tier: 1,
    type: "material",
    rarity: "common",
    tags: ["test"],
    weight: 1,
    effects: [],
    value_base: 0,
  };

  test("rejects a non-string effect amount", () => {
    expect(() =>
      parseItemRow("x", { ...base, effects: [{ type: "heal", amount: false }] }),
    ).toThrow(/effects\[0\]\.amount/);
  });

  test("accepts a minimal valid row", () => {
    expect(() => parseItemRow("test_item", base)).not.toThrow();
  });

  test("rejects a non-object row", () => {
    expect(() => parseItemRow("x", null)).toThrow(/data is not an object/);
    expect(() => parseItemRow("x", [])).toThrow(/data is not an object/);
  });

  test("rejects a missing required field", () => {
    const { name: _omit, ...noName } = base;
    expect(() => parseItemRow("x", noName)).toThrow(/name/);
  });

  test("rejects a tier outside 1|2|3|4", () => {
    expect(() => parseItemRow("x", { ...base, tier: 5 })).toThrow(/tier/);
    expect(() => parseItemRow("x", { ...base, tier: 0 })).toThrow(/tier/);
  });

  test("rejects an unknown rarity", () => {
    expect(() => parseItemRow("x", { ...base, rarity: "mythic" })).toThrow(/rarity/);
  });

  test("rejects an unknown durability_tier when present", () => {
    expect(() => parseItemRow("x", { ...base, durability_tier: "reinforce" })).toThrow(
      /durability_tier/,
    );
  });

  test("accepts the 4 valid durability tiers", () => {
    for (const t of ["fragile", "standard", "reinforced", "masterwork"]) {
      expect(() =>
        parseItemRow("x", {
          ...base,
          type: "weapon",
          ...weaponFixture.profiles.dagger_balanced,
          damage_dice: "1d6",
          durability_tier: t,
        }),
      ).not.toThrow();
    }
  });

  test("rejects an effect missing its type", () => {
    expect(() => parseItemRow("x", { ...base, effects: [{ target: "self" }] })).toThrow(
      /effects\[0\]\.type/,
    );
  });

  test.each([
    ["condition_immunities", "charmd"],
    ["save_advantages", "luck"],
    ["advantage_vs", "trip"],
  ])("rejects an unknown structured effect token in %s", (field, token) => {
    expect(() =>
      parseItemRow("x", { ...base, effects: [{ type: "utility", [field]: [token] }] }),
    ).toThrow(new RegExp(`effects\\[0\\]\\.${field}.*${token}`));
  });

  test.each(["condition_immunity", "save_advantage", "conditionImmunities"])(
    "rejects unknown effect key %s",
    (key) => {
      expect(() =>
        parseItemRow("x", { ...base, effects: [{ type: "weapon", [key]: ["charmed"] }] }),
      ).toThrow(new RegExp(`effects\\[0\\].*unknown key.*${key}`));
    },
  );

  test.each(["blessed", "temporary_hollowed"])(
    "rejects non-blockable condition immunity %s",
    (token) => {
      expect(() =>
        parseItemRow("x", {
          ...base,
          effects: [{ type: "utility", condition_immunities: [token] }],
        }),
      ).toThrow(new RegExp(`effects\\[0\\]\\.condition_immunities.*${token}`));
    },
  );

  test.each([
    ["condition_immunities", "charmed"],
    ["save_advantages", "wisdom"],
    ["advantage_vs", "prone"],
  ])("rejects malformed %s arrays", (field, token) => {
    expect(() =>
      parseItemRow("x", { ...base, effects: [{ type: "utility", [field]: token }] }),
    ).toThrow(new RegExp(`effects\\[0\\]\\.${field}`));
    expect(() =>
      parseItemRow("x", { ...base, effects: [{ type: "utility", [field]: [1] }] }),
    ).toThrow(new RegExp(`effects\\[0\\]\\.${field}`));
  });

  test("rejects a malformed attunement union", () => {
    expect(() => parseItemRow("x", { ...base, attunement: { kind: "sometimes" } })).toThrow(
      /attunement/,
    );
    expect(() => parseItemRow("x", { ...base, attunement: { kind: "class" } })).toThrow(
      /attunement\.class/,
    );
    expect(() => parseItemRow("x", { ...base, attunement: true })).toThrow(/attunement/);
  });

  test("accepts the 3 attunement variants", () => {
    expect(() => parseItemRow("x", { ...base, attunement: { kind: "none" } })).not.toThrow();
    expect(() => parseItemRow("x", { ...base, attunement: { kind: "required" } })).not.toThrow();
    expect(() =>
      parseItemRow("x", { ...base, attunement: { kind: "class", class: "caster" } }),
    ).not.toThrow();
  });

  test("validates art_template.vars are strings", () => {
    expect(() =>
      parseItemRow("x", {
        ...base,
        art_template: { template_id: "t", vars: { a: 1 } },
      }),
    ).toThrow(/art_template\.vars/);
  });

  test("requires damage_dice on a weapon", () => {
    expect(() =>
      parseItemRow("x", {
        ...base,
        type: "weapon",
        ...weaponFixture.profiles.dagger_balanced,
        durability_tier: "standard",
      }),
    ).toThrow(/damage_dice/);
  });

  test("requires ac on armor and shield", () => {
    expect(() =>
      parseItemRow("x", { ...base, type: "armor", durability_tier: "standard" }),
    ).toThrow(/\bac\b/);
    expect(() =>
      parseItemRow("x", { ...base, type: "shield", durability_tier: "standard" }),
    ).toThrow(/\bac\b/);
  });

  test("requires durability_tier on equippable types", () => {
    expect(() =>
      parseItemRow("x", {
        ...base,
        type: "weapon",
        ...weaponFixture.profiles.dagger_balanced,
        damage_dice: "1d6",
      }),
    ).toThrow(/durability_tier/);
    expect(() => parseItemRow("x", { ...base, type: "tool" })).toThrow(/durability_tier/);
  });

  test("does not require structured fields on non-equippable types", () => {
    expect(() => parseItemRow("x", { ...base, type: "consumable" })).not.toThrow();
    expect(() => parseItemRow("x", { ...base, type: "material" })).not.toThrow();
  });
});

test("magical weapon classification and boolean validation", async () => {
  const rows = await loadItemsJson();
  const magical = rows.filter((r) =>
    (r.effects as Record<string, unknown>[]).some((e) => e.magical),
  );
  expect(magical.map((r) => r.id).sort()).toEqual([
    "architects_edge",
    "blade_of_the_ashmark",
    "hollow_edge_blade",
    "veil_forged_greatblade",
  ]);
  for (const row of magical) expect(() => parseItemRow(row.id as string, row)).not.toThrow();
  const row = rows.find((r) => r.id === "shortsword_basic")!;
  expect(() =>
    parseItemRow(row.id as string, { ...row, effects: [{ type: "weapon", magical: "true" }] }),
  ).toThrow("magical");
});

test("the normalized profiles cover the entire weapon catalog", async () => {
  const weapons = (await loadItemsJson()).filter((item) => item.type === "weapon");
  const ids = weapons.map((row) => row.id as string);
  expect(ids.toSorted()).toEqual(Object.keys(weaponFixture.profiles).toSorted());
  for (const row of weapons) {
    const id = row.id as keyof typeof weaponFixture.profiles;
    expect(row.subtype).toBeUndefined();
    const parsed = parseItemRow(id, row);
    expect(parsed).toMatchObject(weaponFixture.profiles[id]);
  }
});

test.each(Object.entries(weaponFixture.malformed_weapons))(
  "refuses weapon mutation %s",
  async (_, mutation) => {
    const origin = (await loadItemsJson()).find((row) => row.id === "dagger_balanced")!;
    const row = { ...origin, ...weaponFixture.profiles.dagger_balanced, ...mutation.set };
    for (const key of mutation.delete) delete (row as Record<string, unknown>)[key];
    expect(() => parseItemRow("bad_weapon", row)).toThrow(`items[bad_weapon].${mutation.field}`);
  },
);
