import { ACTION_ALIASES, COMBAT_ALIASES, SFX, TEXTURES } from "@/generated/media";

type SoundAsset = number;
export type SoundName = keyof typeof SFX;

const ASSET_BY_STEM: Partial<Record<string, SoundAsset>> = { ...SFX, ...TEXTURES };
const SOUNDS: Record<string, SoundAsset> = { ...SFX };

export function mergeSoundRows(
  target: Record<string, SoundAsset>,
  rows: Array<{ id: string; asset: string }>,
  assets: Partial<Record<string, SoundAsset>>,
  label: string,
): void {
  for (const row of rows) {
    // Prototype members are not bundled assets.
    const source = Object.hasOwn(assets, row.asset) ? assets[row.asset] : undefined;
    if (source === undefined) throw new Error(`Unmapped ${label} sound asset: ${row.asset}`);
    Object.defineProperty(target, row.id, {
      value: source,
      enumerable: true,
      writable: true,
      configurable: true,
    });
  }
}
mergeSoundRows(SOUNDS, COMBAT_ALIASES, ASSET_BY_STEM, "combat");
mergeSoundRows(SOUNDS, ACTION_ALIASES, ASSET_BY_STEM, "action");

const SOUND_NAMES = Object.keys(SOUNDS);

export function lookupSound(name: string): SoundAsset | null {
  return Object.hasOwn(SOUNDS, name) ? SOUNDS[name] : null;
}

export function knownSoundNames(): string[] {
  return SOUND_NAMES;
}
