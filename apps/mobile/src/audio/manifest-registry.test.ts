import { expect, test } from "bun:test";
import actionSounds from "../../../../content/action_sounds.json";
import manifest from "../../../../content/audio_manifest.json";
import combatSounds from "../../../../content/combat_sounds.json";
import { knownMusicStates } from "./music-registry";
import { knownSoundNames } from "./sound-registry";
import { knownSoundscapeNames, knownTextureNames } from "./soundscape-registry";

test("bundled manifest ids match the playable registry entries by kind", () => {
  const aliases = new Map([...combatSounds, ...actionSounds].map(({ id, asset }) => [id, asset]));
  const registry = {
    soundscape: knownSoundscapeNames(),
    music: knownMusicStates(),
    sfx: [...knownSoundNames().map((name) => aliases.get(name) ?? name), ...knownTextureNames()],
  };
  for (const kind of ["soundscape", "music", "sfx"] as const) {
    const bundled = manifest
      .filter((entry) => entry.status === "bundled" && entry.kind === kind)
      .map((entry) => entry.id);
    expect([...new Set(registry[kind])].sort()).toEqual(bundled.sort());
  }
});
