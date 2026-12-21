import type { Attack } from "./creature";
import type { DamageType } from "./creature_damage_affinity";

export type Recharge =
  { kind: "roll"; die: 6; threshold: number } | { kind: "encounter" | "round"; uses: number };
export type DurabilityRider = {
  save: "STR" | "DEX" | "CON" | "INT" | "WIS" | "CHA";
  dc: number;
  dice: string;
  target: "selected_player_held_item";
};
export type DamageRider = { dice: string; damage_type: DamageType };
export type PreparedDamage = { damage: string; damage_type: DamageType; ignores_resistance: true };
export type CriticalSave = {
  save: "STR" | "DEX" | "CON" | "INT" | "WIS" | "CHA";
  dc: number;
  applies_condition: string;
  stage?: 1;
};
export type SummonConstructs = {
  kind: "summon_constructs";
  recharge: { kind: "encounter"; uses: 1 };
  summon: {
    count_dice: string;
    lifetime_rounds: number;
    placement_radius_ft: number;
    construct: { hp: number; ac: number; speed: number; slam: Attack };
  };
};

export type ChoirEffect =
  | {
      kind: "charm";
      save: string;
      dc: number;
      duration_dice: "1d4";
      movement: "approach_source";
      recharge?: Recharge;
    }
  | { kind: "silence"; radius_ft: number; rounds: number; recharge?: Recharge }
  | {
      kind: "spell_redirect";
      save: string;
      dc: number;
      trigger: "verbal_spell";
      redirect: "caster";
    };
