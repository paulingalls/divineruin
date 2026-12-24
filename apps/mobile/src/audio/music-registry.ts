import type { MixingSettings } from "./mixing";
import { MUSIC } from "@/generated/media";

export type MusicState = string;

export interface MusicEntry {
  mixing?: MixingSettings;
  asset: number;
  loop: boolean;
  durationMs: number;
}

export const COMBAT_MUSIC = { standard: "combat_standard", boss: "combat_boss" } as const;

const BUNDLED_MUSIC_STATES = Object.keys(MUSIC);

export function lookupMusic(state: MusicState): MusicEntry | null {
  return Object.hasOwn(MUSIC, state) ? MUSIC[state as keyof typeof MUSIC] : null;
}

export function knownBundledMusicStates(): MusicState[] {
  return BUNDLED_MUSIC_STATES;
}
