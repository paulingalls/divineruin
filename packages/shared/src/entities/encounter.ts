import {
  validateActionExtensions,
  type ActionExtensions,
  type Recharge,
  type DurabilityRider,
  type ChoirEffect,
  type SummonConstructs,
} from "./action_contracts";

import { STILL_ACTION_KINDS, type StillEffect } from "./action_contracts_still";

// The 5 encounter roles. Value array is the single source of truth; the union is derived from it,
// so adding a role here updates both the type and the conformance test (which imports the array).
export const ENCOUNTER_ROLE_VALUES = ["minion", "standard", "elite", "boss", "named"] as const;
export type EncounterRole = (typeof ENCOUNTER_ROLE_VALUES)[number];

// The kinds an enemy action resolves as, mirrored from apps/agent/encounter_actions.py (constraint 7).
// An absent `kind` is "attack"; social mark actions never roll or carry strike fields.
export const ENCOUNTER_ACTION_KIND_VALUES = [
  "attack",
  "command",
  "accusation",
  "healing",
  "prepare_attack",
  "summon_constructs",
  "charm",
  "silence",
  "spell_redirect",
  ...STILL_ACTION_KINDS,
] as const;
export type EncounterActionKind = (typeof ENCOUNTER_ACTION_KIND_VALUES)[number];
const pythonRepr = (value: unknown): string => {
  if (value === undefined || value === null) return "None";
  if (typeof value === "string") return `'${value}'`;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return JSON.stringify(value);
};
export const CONDITION_NAMES = [
  "wounded",
  "outlined",
  "guiding_light_mark",
  "invisible",
  "slowed",
  "stunned",
  "prone",
  "grappled",
  "restrained",
  "incapacitated",
  "paralyzed",
  "poisoned",
  "blessed",
  "shielded",
  "enraged",
  "exhausted",
  "blinded",
  "frightened",
  "charmed",
  "taunted",
  "deafened",
  "shaken",
  "petrified",
  "cursed",
  "inspired",
  "regenerating",
  "precise_strike",
  "iron_stance",
  "divine_ward",
  "shield_of_faith",
  "beacon_of_hope",
  "protection_from_hollow",
  "reckless_assault",
  "crippled",
  "frost_slowed",
  "reactions_suppressed",
  "studied_weakness",
  "hollowed",
  "temporary_hollowed",
  "iron_resolve",
  "battle_cry",
  "war_cry_rally",
  "worthy_foe",
  "mark_of_justice",
  "incorporeal",
] as const;
export const RESISTANCE_TAG_VALUES = [
  "pragmatic",
  "emotional",
  "suspicious",
  "cowardly",
  "devout",
  "greedy",
  "honorable",
] as const;

// Runtime actions translated from the creature catalog.
interface EncounterActionBase {
  name: string;
  properties: string[];
  description?: string;
}

// An attack deals `damage`; condition and half-damage fields select its post-hit or save-only shape.
export interface EncounterAttackAction extends EncounterActionBase {
  spell_focus_cost?: number;
  magical?: boolean;
  auto_hit?: true;
  bonus_damage?: import("./action_contracts").DamageRider;
  critical_save?: import("./action_contracts").CriticalSave;
  durability_rider?: DurabilityRider;
  resolution?: "save" | "hit_then_save";
  save_success_damage?: "none" | "half";
  conditions_on_failure?: { applies_condition: string; duration: number | null; stage?: 1 }[];
  conditions_on_success?: { applies_condition: string; duration: number | null; stage?: 1 }[];
  reach?: number;
  type?: "melee" | "ranged" | "area";
  kind?: "attack";
  damage: string; // dice expression, e.g. "1d8", or "0" for a save-gated condition row
  damage_type: string; // "slashing" | "piercing" | ... | "none"
  ranged?: boolean;
  applies_condition?: string;
  save?: string;
  dc?: number;
  shape?: "cone";
  half_on_success?: boolean;
  escape_dc?: number;
  attack_source?: "catalog";
  self_heal?: "damage_dealt";
  to_hit?: number;
  advantage?: boolean;
  duration?: number;
  recharge?: Recharge;
}

export interface EncounterCommandAction extends EncounterActionBase {
  kind: "command";
}

export interface EncounterAccusationAction extends EncounterActionBase {
  kind: "accusation";
}

export interface EncounterHealingAction extends EncounterActionBase {
  kind: "healing";
  reach: number;
  target_group: "allied_bandits";
  healing: string;
  recharge?: Recharge;
}

export interface EncounterPrepareAttackAction extends EncounterActionBase {
  kind: "prepare_attack";
  advantage?: true;
  on_hit:
    { applies_condition: string; duration: number } | import("./action_contracts").PreparedDamage;
  recharge?: Recharge;
}

export type EncounterAction =
  | EncounterAttackAction
  | EncounterCommandAction
  | EncounterAccusationAction
  | EncounterHealingAction
  | EncounterPrepareAttackAction
  | (EncounterActionBase & (ChoirEffect | StillEffect | SummonConstructs));

export function encounterActionKind(action: {
  name?: unknown;
  kind?: unknown;
}): EncounterActionKind {
  const kind = action.kind === undefined ? "attack" : action.kind;
  if (!(ENCOUNTER_ACTION_KIND_VALUES as readonly unknown[]).includes(kind)) {
    throw new Error(
      `action ${pythonRepr(action.name)} has unknown kind ${pythonRepr(kind)}; expected one of ('${ENCOUNTER_ACTION_KIND_VALUES.join("', '")}')`,
    );
  }
  return kind as EncounterActionKind;
}

const SAVE_KEYS = new Set([
  "strength",
  "dexterity",
  "constitution",
  "intelligence",
  "wisdom",
  "charisma",
  "str",
  "dex",
  "con",
  "int",
  "wis",
  "cha",
]);

// Mirrors combat_init_validation.validate_enemy_action_shapes; `enemy` is its `enemy 'id'` prefix.
export function validateEncounterActionShape(
  action: ActionExtensions & {
    name?: unknown;
    damage?: unknown;
    applies_condition?: unknown;
    save?: unknown;
    dc?: unknown;
    half_on_success?: unknown;
    properties?: unknown;
    escape_dc?: unknown;
  },
  enemy?: string,
): void {
  const label =
    enemy === undefined
      ? `action ${String(action.name)}`
      : `${enemy} action ${pythonRepr(action.name)}`;
  validateActionExtensions(action, enemy?.replace(/^enemy '(.*)'$/, "$1") ?? "action");
  if (
    Array.isArray(action.properties) &&
    action.properties.includes("grapple") &&
    !Number.isInteger(action.escape_dc)
  )
    throw new Error(
      `${label} grapple action needs an int 'escape_dc', got ${pythonRepr(action.escape_dc)}`,
    );
  const condition = action.applies_condition ?? undefined;
  if (condition !== undefined && !(CONDITION_NAMES as readonly unknown[]).includes(condition))
    throw new Error(`${label} applies_condition ${pythonRepr(condition)} is not a known condition`);
  const halfOnSuccess = action.half_on_success === true;
  if (condition !== undefined || halfOnSuccess) {
    const save = typeof action.save === "string" ? action.save.toLowerCase() : "";
    if (!SAVE_KEYS.has(save)) {
      throw new Error(
        `${label} condition/save damage needs a valid 'save' attribute, got ${pythonRepr(action.save)}`,
      );
    }
    if (!Number.isInteger(action.dc)) {
      throw new Error(
        `${label} condition/save damage needs an int 'dc', got ${pythonRepr(action.dc)}`,
      );
    }
  }
  if (
    halfOnSuccess &&
    (action.damage === undefined ||
      action.damage === "" ||
      action.damage === "0" ||
      action.damage === 0)
  ) {
    throw new Error(`${label} half_on_success needs non-zero 'damage'`);
  }
}

const MARK_FORBIDDEN_FIELDS = ["damage", "damage_type", "applies_condition"] as const;

// Mirrors encounter_actions.validate_encounter_actions.
export function validateEncounterActionKind(
  action: ActionExtensions & { name?: unknown; kind?: unknown; spell_focus_cost?: unknown },
  enemy: string,
): void {
  const kind = encounterActionKind(action);
  validateActionExtensions(action, enemy.replace(/^enemy '(.*)'$/, "$1"));
  if ("spell_focus_cost" in action) {
    const cost = action.spell_focus_cost;
    if (typeof cost !== "number" || !Number.isInteger(cost) || cost < 0)
      throw new Error(
        `${enemy} ${pythonRepr(action.name)}.spell_focus_cost: expected a nonnegative integer`,
      );
  }
  if (kind !== "command" && kind !== "accusation") return;
  const carried = MARK_FORBIDDEN_FIELDS.filter((key) => key in action);
  if (carried.length)
    throw new Error(
      `${enemy} ${kind} ${pythonRepr(action.name)} must not carry ['${carried.join("', '")}']: a mark action never rolls`,
    );
}

// A Boss's unique signature ability (authored content, not generated). derive_role_stats attaches
// it to the derived Boss; its in-combat firing is story-003.
export interface SignatureAbility {
  name: string;
  description: string;
  save?: string; // the attribute a target rolls to resist, when the signature forces a save
}

// A faction reputation gate (ashmark_patrol): combat is averted when the player is allied at or
// above the named tier.
export interface StanceGate {
  faction: string;
  allied_at_or_above: string;
}

export interface EncounterEnemy {
  id: string;
  creature_id: string;
  role: EncounterRole;
}

export interface Encounter {
  id: string;
  name: string;
  description?: string;
  recommended_party_level: number;
  recommended_party_size?: number;
  difficulty: string; // "easy" | "moderate" | "hard"
  enemies: EncounterEnemy[];
  vessel?: "aboard_moving" | "boarding";
  witness?: string;
  accused?: string[];
  stance_gate?: StanceGate;
  scene_placement: ScenePlacement;
}

export function validateEncounterEnemyTier(
  encounterId: string,
  enemy: { id?: unknown; tier?: unknown },
): void {
  if (
    typeof enemy.tier !== "number" ||
    !Number.isInteger(enemy.tier) ||
    enemy.tier < 1 ||
    enemy.tier > 4
  ) {
    throw new Error(
      `encounter '${encounterId}' enemy '${String(enemy.id)}' has invalid tier ${String(enemy.tier)}`,
    );
  }
}

export interface SpatialPoint {
  x: number;
  y: number;
  z: number;
}
export type SpatialZone =
  | { center_id: string; radius_ft: number }
  | { kind: "silence" | "smoke"; center_id: string; radius_ft: number };
export type SpatialMovementArea = {
  kind: "water" | "mud";
  excluded_actor_ids: string[];
} & (
  | { shape: "sphere"; center: SpatialPoint; radius_ft: number }
  | { shape: "rectangle"; min: SpatialPoint; max: SpatialPoint }
);

export interface ScenePlacement {
  party_start: SpatialPoint;
  companion_start: SpatialPoint;
  actors: Record<string, SpatialPoint>;
  locations: Record<string, SpatialPoint>;
  zones: Record<string, SpatialZone>;
  movement_areas?: Record<string, SpatialMovementArea>;
}
