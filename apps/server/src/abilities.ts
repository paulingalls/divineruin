import { catalogCell } from "./release-context.ts";
import type { Ability, Cost } from "@divineruin/shared";
import { sql } from "./db.ts";
import { validateContentRow } from "./content-schema.ts";
import { getSpell } from "./spells.ts";

const abilities = catalogCell<ReadonlyMap<string, Ability>>("abilities", new Map());

// get_ability is fail-loud (raises on unknown); get_archetype_abilities is a list query
// returning [] for unknown — constraint m22-ability-accessor-semantics, mirroring Python.
export function getAbility(id: string): Ability {
  const ability = abilities.get().get(id);
  if (!ability) throw new Error(`Unknown ability: ${id}`);
  return ability;
}

export function getArchetypeAbilities(archetypeId: string): Ability[] {
  return Array.from(abilities.get().values()).filter((a) => a.archetype_id === archetypeId);
}

export function setAbilities(map: ReadonlyMap<string, Ability>): void {
  abilities.set(map);
}

export function listAbilities(): Ability[] {
  return Array.from(abilities.get().values());
}

export async function parseAbilityRow(id: string, raw: unknown): Promise<Ability> {
  const data = await validateContentRow<Ability>(
    "archetype_abilities",
    "archetype_abilities.json",
    id,
    raw,
  );
  const {
    archetype_id,
    name,
    ability_type,
    level_requirement,
    effect,
    narration_cue,
    spell_id,
    applies_condition,
    save,
    dc_attribute,
    window,
  } = data;
  return {
    id,
    archetype_id,
    name,
    ability_type,
    level_requirement,
    effect,
    narration_cue,
    cost: resolveCost(data),
    spell_id,
    applies_condition: applies_condition ?? undefined,
    save,
    dc_attribute,
    window,
  };
}

function resolveCost(data: Ability): Cost {
  if (data.spell_id !== undefined) {
    return { stamina: 0, focus: getSpell(data.spell_id).focus_cost, scaling: null };
  }
  const { stamina, focus, scaling } = data.cost;
  return { stamina, focus, scaling };
}

export async function loadAbilities(): Promise<void> {
  const rows = await sql<{ id: string; data: unknown }[]>`
    SELECT id, data FROM archetype_abilities
  `;
  // Build the local map then swap in one synchronous step, so a malformed row fails
  // loud WITHOUT wiping an already-loaded map (mirrors the Python loader's discipline).
  const map = new Map<string, Ability>();
  for (const row of rows) {
    map.set(row.id, await parseAbilityRow(row.id, row.data));
  }
  abilities.set(map);
  console.log(`Loaded ${map.size} archetype abilities`);
}
