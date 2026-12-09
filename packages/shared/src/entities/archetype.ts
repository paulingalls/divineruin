import type { WeaponProficiency } from "../weapon-proficiency";
// Runtime archetype chassis with normalized magic source.

import type { SpellTier } from "./spell";

export type HpCategory = "martial" | "primal_divine" | "arcane_shadow";

export type ResourcePattern = "stamina_only" | "focus_only" | "focus_primary" | "split";

// M8: the archetype's magic source binding — single source for primary casters, "cross"
// for Bard; null/absent for pure martials. "cross" intentionally differs from the spell
// catalog's SpellSource (only single sources index the catalog).
export type MagicSource = "arcane" | "divine" | "primal" | "cross";
export interface PoolFormula {
  base: number;
  attribute: string;
  level_divisor: number; // 1=+level, 2=+level//2, 3=+level//3, 0=flat
}

export interface ArchetypeHp {
  base: number;
  growth: number;
  category: HpCategory;
}

export interface ArchetypeResource {
  pattern: ResourcePattern;
  stamina_formula: PoolFormula | null; // null = archetype has no stamina pool
  focus_formula: PoolFormula | null; // null = archetype has no focus pool
}

export interface StartingSkills {
  options: string[];
  num_choices: number;
}

export interface Archetype {
  id: string;
  hp: ArchetypeHp;
  resource: ArchetypeResource;
  save_proficiencies: string[];
  armor_proficiencies: string[];
  weapon_proficiencies: WeaponProficiency[];
  starting_skills: StartingSkills;
  magic_source: MagicSource | null; // M8; null for pure martials (no magic)
  spell_tier_min_levels: Partial<Record<SpellTier, number>>;
}
