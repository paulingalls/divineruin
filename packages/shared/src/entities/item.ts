import type { WeaponProfile } from "../weapon-proficiency";
export interface ItemEffect {
  magical?: boolean;
  type: string;
  target?: string;
  amount?: string;
  value?: number | string;
  trigger?: string;
  description?: string;
  condition_immunities?: string[];
  save_advantages?: string[];
  advantage_vs?: string[];
}

export interface ItemArtTemplate {
  asset_id?: string;
  template_id: string;
  vars: Record<string, string>;
}

// Attunement is a discriminated union with a canonical "none" so callers never
// disambiguate absent/false/""/class-string by truthiness (debt d30d41fdb474).
// `class` is present only when kind is "class"; it holds EITHER a class-GROUP
// token (e.g. "caster") OR a concrete class id (e.g. "artificer"). The agent
// resolves either form to the concrete player classes that satisfy it via
// class_groups.resolve_attunement_classes (story-010 AC#5). Enforcement
// (matching a player's class at equip/use) is deferred — no caller exists in M5.4.
export type ItemAttunement =
  { kind: "none" } | { kind: "required" } | { kind: "class"; class: string };

export interface Item extends Partial<WeaponProfile> {
  id: string;
  name: string;
  tier: 1 | 2 | 3 | 4;
  type: string;
  subtype?: string;
  rarity: string;
  description?: string;
  tags: string[];
  weight: number;
  effects: ItemEffect[];
  value_base: number;
  value_modifiers?: Record<string, number>;
  lore?: string;
  found_in?: string[];

  // M5.0 widening — optional crafting-system fields populated incrementally by M5.1-M5.4.
  // All fields are optional so existing content/items.json entries validate as-is.
  durability_tier?: "fragile" | "standard" | "reinforced" | "masterwork";
  current_hits?: number;
  damage_dice?: string;
  damage_bonus?: number;
  properties?: string[];
  // Dual meaning, disambiguated by item `type`: BASE armor class when type==="armor",
  // AC BONUS when type==="shield". The SSOT for armor/shield AC — never duplicated into
  // effects[] (content invariant in items-load.test.ts; concern 60ea16c19dfc).
  ac?: number;
  armor_properties?: string[];
  audio_cue?: string;
  attunement?: ItemAttunement;
  quest_only?: boolean;
  art_template?: ItemArtTemplate;
}
