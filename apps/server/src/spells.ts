import { catalogCell } from "./release-context.ts";
import type { Spell } from "@divineruin/shared";
import { validateContentRow } from "./content-schema.ts";
import { sql } from "./db.ts";
import { parseJsonb } from "./parse-jsonb.ts";

const spells = catalogCell<ReadonlyMap<string, Spell>>("spells", new Map());

// getSpell is fail-loud (raises on unknown); getSpellsBySource is a list query
// returning [] for unknown — mirroring Python get_spell / get_spells_by_source.
export function getSpell(id: string): Spell {
  const spell = spells.get().get(id);
  if (!spell) throw new Error(`Unknown spell: ${id}`);
  return spell;
}

export function getSpellsBySource(source: string): Spell[] {
  return Array.from(spells.get().values()).filter((s) => s.source === source);
}

export function listSpells(): Spell[] {
  return Array.from(spells.get().values());
}

export function setSpells(map: ReadonlyMap<string, Spell>): void {
  spells.set(map);
}

type SpellRow = Omit<Spell, "max_targets"> & {
  concentration: boolean;
  max_targets?: number | null;
};

export async function parseSpellRow(id: string, raw: unknown): Promise<Spell> {
  const data = await validateContentRow<SpellRow>(
    "spells",
    "spells.json",
    id,
    parseJsonb<unknown>(raw),
  );
  const {
    name,
    source,
    spell_tier,
    focus_cost,
    mechanics,
    narration_cue,
    verbal,
    hostile,
    reaction_window,
    concentration,
    concentration_duration_seconds,
    max_targets,
    save_condition,
    wild_shape,
  } = data;
  return {
    id,
    ...(data.retired === undefined ? {} : { retired: data.retired }),
    name,
    source,
    spell_tier,
    focus_cost,
    mechanics,
    narration_cue,
    verbal,
    hostile,
    ...(reaction_window === undefined ? {} : { reaction_window }),
    ...(concentration ? { concentration_duration_seconds } : {}),
    ...(max_targets == null ? {} : { max_targets }),
    ...(save_condition === undefined ? {} : { save_condition }),
    ...(wild_shape === undefined
      ? {}
      : {
          wild_shape: {
            stamina_cost: wild_shape.stamina_cost,
            forms: wild_shape.forms.map(({ creature_id, min_level }) => ({
              creature_id,
              min_level,
            })),
          },
        }),
  };
}

export async function parseSpellCatalog(
  rows: { id: string; data: unknown }[],
): Promise<Map<string, Spell>> {
  const map = new Map<string, Spell>();
  for (const { id, data } of rows) map.set(id, await parseSpellRow(id, data));
  return map;
}

export async function loadSpells(): Promise<void> {
  const rows = await sql<{ id: string; data: unknown }[]>`SELECT id, data FROM spells`;
  const map = await parseSpellCatalog(rows);
  setSpells(map);
  console.log(`Loaded ${map.size} spells`);
}
