// Bun's file loader exposes the paths that Metro's literal requires will bundle.
import { knownSoundNames, lookupSound } from "@/audio/sound-registry";
import {
  knownSoundscapeNames,
  knownTextureNames,
  lookupSoundscape,
  lookupTexture,
} from "@/audio/soundscape-registry";
import { knownBundledMusicStates, lookupMusic } from "@/audio/music-registry";

function sources(names: string[], lookup: (name: string) => number | null) {
  return Object.fromEntries(names.map((name) => [name, lookup(name)]));
}

console.log(
  JSON.stringify({
    sound: sources(knownSoundNames(), lookupSound),
    soundscape: sources(knownSoundscapeNames(), (tag) => lookupSoundscape(tag)?.asset ?? null),
    texture: sources(knownTextureNames(), lookupTexture),
    music: sources(knownBundledMusicStates(), (state) => lookupMusic(state)?.asset ?? null),
  }),
);
