import { catalogCell } from "./release-context.ts";
import type {
  ArchetypeService,
  CombatAction,
  CombatStats,
  CombatVariant,
  RoleArchetype,
} from "@divineruin/shared";
import { sql } from "./db.ts";
import { validateContentRow } from "./content-schema.ts";

const roleArchetypes = catalogCell<ReadonlyMap<string, RoleArchetype>>("roleArchetypes", new Map());

export function getRoleArchetype(id: string): RoleArchetype {
  const archetype = roleArchetypes.get().get(id);
  if (!archetype) throw new Error(`Unknown role archetype: ${id}`);
  return archetype;
}

export function setRoleArchetypes(map: ReadonlyMap<string, RoleArchetype>): void {
  roleArchetypes.set(map);
}

export function listRoleArchetypes(): RoleArchetype[] {
  return Array.from(roleArchetypes.get().values());
}

function projectAction(action: CombatAction): CombatAction {
  const { name, damage, damage_type, properties, effect } = action;
  return { name, damage, damage_type, properties, ...(effect == null ? {} : { effect }) };
}

function projectCombatStats(stats: CombatStats | null): CombatStats | null {
  if (stats === null) return null;
  const { level, hp, ac, attributes, action_pool, save_proficiencies, passives, actives } = stats;
  const { strength, dexterity, constitution, intelligence, wisdom, charisma } = attributes;
  return {
    level,
    hp,
    ac,
    attributes: { strength, dexterity, constitution, intelligence, wisdom, charisma },
    action_pool: action_pool.map(projectAction),
    save_proficiencies: save_proficiencies ?? [],
    passives: passives ?? [],
    actives: actives ?? [],
  };
}

function projectVariant(variant: CombatVariant): CombatVariant {
  const { name, level, hp, ac, action_pool, notes, passives, actives } = variant;
  return {
    name,
    level,
    ...(hp == null ? {} : { hp }),
    ...(ac == null ? {} : { ac }),
    ...(action_pool === undefined ? {} : { action_pool: action_pool.map(projectAction) }),
    ...(notes == null ? {} : { notes }),
    passives: passives ?? [],
    actives: actives ?? [],
  };
}

function projectService(service: ArchetypeService): ArchetypeService {
  const { name, cost, cost_unit, time_to_complete, requirements, description } = service;
  return {
    name,
    cost: typeof cost === "number" ? cost : { min: cost.min, max: cost.max },
    cost_unit,
    ...(time_to_complete == null ? {} : { time_to_complete }),
    ...(requirements == null ? {} : { requirements }),
    ...(description == null ? {} : { description }),
  };
}

export async function parseRoleArchetypeRow(id: string, raw: unknown): Promise<RoleArchetype> {
  const data = await validateContentRow<RoleArchetype>(
    "role_archetypes",
    "role_archetypes.json",
    id,
    raw,
  );
  const {
    name,
    voice_id,
    role_type,
    default_disposition,
    personality_traits,
    knowledge_domains,
    services,
    inventory_pool,
    price_modifier,
    combat_stats,
    combat_variants,
  } = data;
  return {
    id,
    name,
    voice_id,
    role_type,
    default_disposition,
    personality_traits,
    knowledge_domains,
    services: services.map(projectService),
    inventory_pool,
    price_modifier,
    combat_stats: projectCombatStats(combat_stats),
    combat_variants: (combat_variants ?? []).map(projectVariant),
  };
}

export async function loadRoleArchetypes(): Promise<void> {
  const rows = await sql<{ id: string; data: unknown }[]>`
    SELECT id, data FROM role_archetypes
  `;
  // Build the local map then swap in one synchronous step, so a malformed row fails loud
  // WITHOUT wiping an already-loaded map (mirrors the Python loader's discipline).
  const map = new Map<string, RoleArchetype>();
  for (const row of rows) {
    const role = await parseRoleArchetypeRow(row.id, row.data);
    map.set(role.id, role);
  }
  roleArchetypes.set(map);
  console.log(`Loaded ${map.size} role archetypes`);
}
