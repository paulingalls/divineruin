import type { MixingSettings } from "./mixing";
import { SOUNDSCAPES, TEXTURES } from "@/generated/media";

export interface TextureConfig {
  asset: number;
  minInterval: number; // seconds
  maxInterval: number;
  volumeScale: number;
}

export interface SoundscapeEntry {
  mixing?: MixingSettings;
  asset: number;
  textures: TextureConfig[];
}

export type SoundscapeName = keyof typeof SOUNDSCAPES;

const SOUNDSCAPE_NAMES = Object.keys(SOUNDSCAPES) as SoundscapeName[];
const TEXTURE_NAMES = Object.keys(TEXTURES);

export function lookupSoundscape(tag: string): SoundscapeEntry | null {
  return Object.hasOwn(SOUNDSCAPES, tag) ? SOUNDSCAPES[tag as SoundscapeName] : null;
}

export function knownSoundscapeNames(): SoundscapeName[] {
  return SOUNDSCAPE_NAMES;
}

export function lookupTexture(name: string): number | null {
  return Object.hasOwn(TEXTURES, name) ? TEXTURES[name as keyof typeof TEXTURES] : null;
}

export function knownTextureNames(): string[] {
  return TEXTURE_NAMES;
}
