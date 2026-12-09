export type GodSynergyType = "natural" | "divine" | "unexpected";
interface GodSynergyClauseFields {
  effect: string;
  status: "active" | "pending";
  resolution: "narrated" | "engine";
  implementation_id?: string;
}
export type GodSynergyClause = GodSynergyClauseFields &
  (
    | { kind?: never }
    | { kind: "context_check"; synergy_context: string; skill: string | null; bonus: number }
  );

export interface GodSynergyRow {
  type: GodSynergyType;
  name: string;
  clauses: GodSynergyClause[];
}

export interface God {
  god_id: string;
  layer_1_gift: GodLayer1Gift;
  layer_2_resonance: GodResonance;
  layer_3_tier_abilities: Record<GodTier, GodTierAbility>;
  layer_4_synergy_matrix: Record<string, GodSynergyRow>;
  [legacyField: string]: unknown;
}
export interface GodLayer1Gift {
  id: string;
  name: string;
  effect: string;
  trigger: string;
  status: "active";
  recharge: "always" | "per_encounter" | "short_rest" | "long_rest";
  resolution?: "narrated" | "engine";
  implementation_id?: string;
  mechanics?: unknown;
}
export type GodTier = "acknowledged" | "devoted" | "exalted";
export interface GodTierAbility {
  implementation_id?: string;
  id: string;
  name: string;
  effect: string;
  status: "active" | "pending";
  resolution: "narrated" | "engine";
  recharge: "always" | "short_rest" | "long_rest" | "per_session";
}
export interface GodResonance {
  name: string;
  effect: string;
  modifiers: GodModifier[];
}
export type GodModifier =
  | { kind: "flickering_damage_dice"; applies_to: "arcane_flickering"; value: number }
  | {
      kind: "generation_delta";
      applies_to: "combat_aid" | "natural_ground" | "hidden_or_stealthed" | "unvisited_location";
      value: number;
    }
  | { kind: "ward_penalty_immunity"; applies_to: "inside_active_veil_ward"; value: true }
  | { kind: "primal_multiplier_steps"; applies_to: "primal_on_natural_ground"; value: number }
  | { kind: "generation_override"; applies_to: "healing" | "target_at_zero_hp"; value: number }
  | { kind: "generation_multiplier"; applies_to: "wrongdoer_target"; value: number }
  | { kind: "echo_roll_choice"; applies_to: "overreach"; value: number };
