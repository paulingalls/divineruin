// Runtime specialization fork or passive milestone grant.

export type MilestoneTier = "identity" | "power" | "mastery" | "legend";
export type MilestoneKind = "specialization_fork" | "auto_grant";

export interface SpecializationOption {
  id: string;
  name: string;
  description: string;
}

export interface Grant {
  name: string;
  effect: string;
  flag: string | null; // combat-math marker (e.g. extra_attack); null if narrative-only
}

export interface Milestone {
  id: string;
  archetype_id: string;
  tier: MilestoneTier;
  level: number;
  kind: MilestoneKind;
  patron_deferred: boolean;
  specialization_options: SpecializationOption[];
  grant: Grant | null;
  narration_cue: string;
}
