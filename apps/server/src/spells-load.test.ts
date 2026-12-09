import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import { test, expect, describe, afterAll } from "bun:test";
import { parseSpellRow, getSpell, getSpellsBySource, setSpells } from "./spells.ts";
import type { Spell } from "@divineruin/shared";

const SPELLS_PATH = packFile("spells.json");

const SPELL_COUNT = 87;
const SOURCE_COUNT = 3;
const SOURCE_PARTITIONS: Record<string, number> = { arcane: 30, divine: 28, primal: 29 };

async function loadSpellsJson(): Promise<Record<string, unknown>[]> {
  const raw: unknown = await Bun.file(SPELLS_PATH).json();
  if (!Array.isArray(raw)) throw new Error("spells.json is not an array");
  return raw as Record<string, unknown>[];
}

const DURATIONS: Record<string, number> = {
  primal_tsunami: 36,
  arcane_hold_person: 60,
  arcane_haste: 60,
  arcane_slow: 60,
  divine_bless: 60,
  divine_beacon_of_hope: 60,
  divine_banishment: 60,
  divine_holy_aura: 60,
  primal_entangle: 60,
  primal_faerie_fire: 60,
  primal_guardian_of_nature: 60,
  primal_earthquake: 60,
  primal_storm_of_vengeance: 60,
  arcane_detect_magic: 600,
  arcane_fly: 600,
  arcane_wall_of_force: 600,
  arcane_maze: 600,
  divine_detect_hollow: 600,
  primal_call_lightning: 600,
  primal_protection_from_hollow: 600,
  primal_wall_of_thorns: 600,
  arcane_invisibility: 3600,
  arcane_arcane_eye: 3600,
  primal_conjure_animals: 3600,
  primal_animal_shapes: 86400,
};

describe("spells.json — parseSpellRow conformance", () => {
  test(`exactly ${SPELL_COUNT} entries, each parses via the production parseSpellRow loader`, async () => {
    const rows = await loadSpellsJson();
    expect(rows).toHaveLength(SPELL_COUNT);
    for (const row of rows) {
      const id = typeof row.id === "string" ? row.id : "<no-id>";
      expect((await parseSpellRow(id, row)).concentration_duration_seconds).toBe(DURATIONS[id]);
    }
  });

  test("the catalog is partitioned 30 arcane / 28 divine / 29 primal", async () => {
    const rows = await loadSpellsJson();
    const counts: Record<string, number> = {};
    for (const row of rows) counts[String(row.source)] = (counts[String(row.source)] ?? 0) + 1;
    expect(counts).toEqual(SOURCE_PARTITIONS);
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

  test("only reaction spells have a reaction window", async () => {
    const spells = await Promise.all(
      (await loadSpellsJson()).map((row) => parseSpellRow(String(row.id), row)),
    );
    expect(
      Object.fromEntries(
        spells
          .filter((spell) => spell.reaction_window)
          .map((spell) => [spell.id, spell.reaction_window]),
      ),
    ).toEqual({
      arcane_shield_spell: "on_targeted",
      primal_bark_skin: "on_hit",
      divine_shield_of_faith: "on_ally_hit",
      primal_natures_grasp: "on_enemy_move",
      arcane_counterspell: "on_spell_cast",
    });
  });

  test("the full casting catalog includes the caster core spells", async () => {
    const rows = await loadSpellsJson();
    const names = new Set(rows.map((r) => String(r.name).toLowerCase()));
    for (const core of [
      "arcane bolt",
      "sacred flame",
      "heal wounds",
      "thorn whip",
      "healing touch",
    ]) {
      expect(names.has(core), `casting catalog must carry core spell ${core}`).toBe(true);
    }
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

  test("getSpellsBySource is non-empty for all 3 sources", async () => {
    const map = await loadParsedMap();
    setSpells(map);
    const sources = new Set(Array.from(map.values()).map((s) => s.source));
    expect(sources.size).toBe(SOURCE_COUNT);
    for (const source of sources) {
      expect(getSpellsBySource(source).length, `${source} has no spells`).toBeGreaterThan(0);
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

const EXPECTED_HOSTILE = new Set([
  "arcane_elemental_burst",
  "arcane_fireball",
  "arcane_lightning_bolt",
  "arcane_wall_of_force",
  "arcane_chain_lightning",
  "arcane_meteor_swarm",
  "divine_sacred_word",
  "divine_turn_undead_hollow",
  "divine_zone_of_truth",
  "divine_flame_strike",
  "divine_holy_aura",
  "divine_miracle",
  "primal_entangle",
  "primal_faerie_fire",
  "primal_call_lightning",
  "primal_plant_growth",
  "primal_wall_of_thorns",
  "primal_guardian_of_nature",
  "primal_ice_storm",
  "primal_earthquake",
  "primal_tsunami",
  "primal_storm_of_vengeance",
  "arcane_frost_touch",
  "arcane_bolt",
  "arcane_spark",
  "arcane_magic_missile",
  "arcane_hold_person",
  "arcane_counterspell",
  "arcane_dispel_magic",
  "arcane_slow",
  "arcane_disintegrate",
  "arcane_power_word_stun",
  "arcane_maze",
  "divine_sacred_flame",
  "divine_guiding_light",
  "divine_command",
  "divine_spiritual_weapon",
  "divine_banishment",
  "divine_divine_judgment",
  "primal_thorn_whip",
  "primal_produce_flame",
  "primal_gust",
  "primal_conjure_animals",
  "primal_natures_grasp",
  "primal_blight",
  "primal_feeblemind",
]);

test("complete hostile classification survives the actual TypeScript loader", async () => {
  const rows = await loadSpellsJson();
  expect(rows).toHaveLength(87);
  const spells = await Promise.all(rows.map((row) => parseSpellRow(String(row.id), row)));
  expect(new Set(spells.map((spell) => spell.id)).size).toBe(87);
  expect(new Set(spells.filter((spell) => spell.hostile).map((spell) => spell.id))).toEqual(
    EXPECTED_HOSTILE,
  );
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
