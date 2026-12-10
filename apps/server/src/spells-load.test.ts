import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import { test, expect, describe, afterAll } from "bun:test";
import { parseSpellRow, getSpell, getSpellsBySource, setSpells } from "./spells.ts";
import type { Spell } from "@divineruin/shared";

const SPELLS_PATH = packFile("spells.json");

async function loadSpellsJson(): Promise<Record<string, unknown>[]> {
  const raw: unknown = await Bun.file(SPELLS_PATH).json();
  if (!Array.isArray(raw)) throw new Error("spells.json is not an array");
  return raw as Record<string, unknown>[];
}

describe("spells.json — parseSpellRow conformance", () => {
  test("the reader preserves authored casting fields", async () => {
    const rows = await loadSpellsJson();
    expect(rows.some((row) => row.concentration_duration_seconds !== undefined)).toBe(true);
    expect(rows.some((row) => row.reaction_window !== undefined)).toBe(true);
    for (const row of rows) {
      const spell = await parseSpellRow(String(row.id), row);
      expect(spell.hostile).toBe(row.hostile as boolean);
      expect(spell.concentration_duration_seconds).toBe(
        row.concentration_duration_seconds as number | undefined,
      );
      expect(spell.reaction_window).toBe(row.reaction_window as Spell["reaction_window"]);
    }
  });

  test("a major spell round-trips its id, source, tier, and focus cost", async () => {
    const rows = await loadSpellsJson();
    const fireball = rows.find((r) => r.id === "arcane_fireball");
    expect(fireball).toBeDefined();
    const parsed = await parseSpellRow("arcane_fireball", fireball!);
    expect(parsed.id).toBe("arcane_fireball");
    expect(parsed.source).toBe("arcane");
    expect(parsed.spell_tier).toBe("major");
    expect(parsed.focus_cost).toBe(5);
  });
});

describe("spells accessors — loadSpells consumer chain", () => {
  async function loadParsedMap(): Promise<Map<string, Spell>> {
    const rows = await loadSpellsJson();
    const map = new Map<string, Spell>();
    for (const row of rows) map.set(row.id as string, await parseSpellRow(row.id as string, row));
    return map;
  }

  // spells.ts is a process-shared cached module in Bun. Restore the default empty
  // registry so later tests see startup state, not this catalog.
  afterAll(() => setSpells(new Map()));

  test("getSpellsBySource returns the loaded rows for each source", async () => {
    const map = await loadParsedMap();
    setSpells(map);
    const sources = new Set(Array.from(map.values()).map((s) => s.source));
    expect(sources.size).toBeGreaterThan(0);
    for (const source of sources) {
      expect(getSpellsBySource(source)).toEqual(
        [...map.values()].filter((spell) => spell.source === source),
      );
    }
  });

  test("getSpell returns a loaded spell by id", async () => {
    setSpells(await loadParsedMap());
    const fireball = getSpell("arcane_fireball");
    expect(fireball.source).toBe("arcane");
    expect(fireball.name).toBe("Fireball");
  });

  test("getSpell is fail-loud on an unknown id", async () => {
    setSpells(await loadParsedMap());
    expect(() => getSpell("no_such_spell_xyz")).toThrow(/no_such_spell_xyz/);
  });

  test("getSpellsBySource returns an empty list for an unknown source", async () => {
    setSpells(await loadParsedMap());
    expect(getSpellsBySource("shadow")).toEqual([]);
  });
});

test("server projections retain speech flags and omit agent casting fields", async () => {
  const id = "arcane_fireball";
  const row = (await loadSpellsJson()).find((entry) => entry.id === id)!;
  const spell = await parseSpellRow(id, { ...row, verbal: false });
  expect(spell.verbal).toBe(false);
  expect(spell.hostile).toBe(true);
  for (const field of ["resonance_by_source", "audio_cue", "sound_id", "concentration"]) {
    expect(spell).not.toHaveProperty(field);
  }
});

test("real hostile condition spells retain their typed profiles", async () => {
  const rows = await loadSpellsJson();
  const parse = (id: string) =>
    parseSpellRow(
      id,
      rows.find((row) => row.id === id),
    );
  expect((await parse("arcane_hold_person")).save_condition).toEqual({
    save: "wisdom",
    condition: "paralyzed",
    resave: "wisdom",
    attribute: "intelligence",
    target_category: "humanoid",
  });
  expect((await parse("arcane_power_word_stun")).save_condition).toEqual({
    save: null,
    condition: "stunned",
    resave: "constitution",
    hp_ceiling: 75,
  });
  expect((await parse("arcane_fireball")).save_condition).toBeUndefined();
});

test("condition spells preserve Slow's cap and Faerie Fire's cube and null re-save", async () => {
  const rows = await loadSpellsJson();
  const slow = await parseSpellRow(
    "arcane_slow",
    rows.find((row) => row.id === "arcane_slow"),
  );
  expect(slow.max_targets).toBe(3);
  expect(slow.save_condition).toEqual({
    save: "wisdom",
    attribute: "intelligence",
    condition: "slowed",
    resave: "wisdom",
  });
  const fire = rows.find((row) => row.id === "primal_faerie_fire");
  expect((await parseSpellRow("primal_faerie_fire", fire)).save_condition).toEqual({
    save: "dexterity",
    attribute: "wisdom",
    condition: "outlined",
    resave: null,
    recipients: { shape: "cube", side_ft: 20 },
  });
});
