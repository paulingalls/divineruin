import type { MixingSettings } from "./mixing";
import { MUSIC } from "@/generated/media";

export type MusicState = string;

export interface MusicEntry {
  mixing?: MixingSettings;
  asset: number;
  loop: boolean;
  durationMs: number;
}

const PLAYABLE_MUSIC_STATES = Object.keys(MUSIC);

export function lookupMusic(state: MusicState): MusicEntry | null {
  return Object.hasOwn(MUSIC, state) ? MUSIC[state as keyof typeof MUSIC] : null;
}

export function knownMusicStates(): MusicState[] {
  return PLAYABLE_MUSIC_STATES;
}
