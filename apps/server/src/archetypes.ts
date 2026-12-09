import type { Archetype, PoolFormula } from "@divineruin/shared";
import { sql } from "./db.ts";
import { validateContentRow } from "./content-schema.ts";

let archetypes: ReadonlyMap<string, Archetype> = new Map();

export function getArchetypeChassis(id: string): Archetype | undefined {
  return archetypes.get(id);
}

export function listArchetypes(): Archetype[] {
  return Array.from(archetypes.values());
}

export function setArchetypes(map: ReadonlyMap<string, Archetype>): void {
  archetypes = map;
}

function projectFormula(formula: PoolFormula | null): PoolFormula | null {
  if (formula === null) return null;
  const { base, attribute, level_divisor } = formula;
  return { base, attribute, level_divisor };
}

export async function parseArchetypeRow(id: string, raw: unknown): Promise<Archetype> {
  const data = await validateContentRow<Archetype>("archetypes", "archetypes.json", id, raw);
  const { base, growth, category } = data.hp;
  const { pattern, stamina_formula, focus_formula } = data.resource;
  const { options, num_choices } = data.starting_skills;
  return {
    id,
    hp: { base, growth, category },
    resource: {
      pattern,
      stamina_formula: projectFormula(stamina_formula),
      focus_formula: projectFormula(focus_formula),
    },
    save_proficiencies: data.save_proficiencies,
    armor_proficiencies: data.armor_proficiencies,
    weapon_proficiencies: data.weapon_proficiencies,
    starting_skills: { options, num_choices },
    magic_source: data.magic_source ?? null,
    spell_tier_min_levels: data.spell_tier_min_levels,
  };
}

export async function loadArchetypes(): Promise<void> {
  const rows = await sql<{ id: string; data: unknown }[]>`
    SELECT id, data FROM archetypes
  `;
  const map = new Map<string, Archetype>();
  for (const row of rows) {
    map.set(row.id, await parseArchetypeRow(row.id, row.data));
  }
  archetypes = map;
  console.log(`Loaded ${map.size} archetypes`);
}
