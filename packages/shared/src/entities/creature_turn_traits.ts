export interface CorruptionField {
  save: "STR" | "DEX" | "CON" | "INT" | "WIS" | "CHA";
  dc: number;
  damage: string;
  damage_type: string;
}
export interface Regeneration {
  hp: number;
  narration_cue: string;
  suppressed_cue: string;
  resumed_cue: string;
}
