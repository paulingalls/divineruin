import type { Recharge, DurabilityRider, ChoirEffect, SummonConstructs } from "./action_contracts";
import type { StillEffect } from "./action_contracts_still";

export { CONDITION_NAMES } from "../vocabulary";
export type EncounterRole = string;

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
  difficulty: string;
  enemies: EncounterEnemy[];
  vessel?: "aboard_moving" | "boarding";
  witness?: string;
  accused?: string[];
  stance_gate?: StanceGate;
  scene_placement: ScenePlacement;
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
