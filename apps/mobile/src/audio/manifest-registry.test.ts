import { packAcceptanceFile } from "../../../../packages/shared/fixtures/pack-file";
// Metro bundles the shipped manifest and its corresponding audio registries.
packAcceptanceFile();

import { packFile } from "../../../../packages/shared/fixtures/pack-file";
import { expect, test } from "bun:test";
import { knownMusicStates } from "./music-registry";
import { knownSoundNames } from "./sound-registry";
import { knownSoundscapeNames, knownTextureNames } from "./soundscape-registry";

const actionSounds = (await Bun.file(packFile("action_sounds.json")).json()) as {
  id: string;
  asset: string;
  export: string;
}[];
const manifest = (await Bun.file(packFile("audio_manifest.json")).json()) as {
  id: string;
  kind: string;
  status: string;
}[];
const combatSounds = (await Bun.file(packFile("combat_sounds.json")).json()) as {
  id: string;
  asset: string;
  export: string;
}[];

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
