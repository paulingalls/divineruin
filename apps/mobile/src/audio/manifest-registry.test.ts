import { DEBUG_SFX, DEBUG_SOUNDSCAPES } from "../../../../apps/server/src/generated/media-ids";
import { packAcceptanceFile, packFile } from "../../../../packages/shared/fixtures/pack-file";
import { expect, test } from "bun:test";
import { MUSIC_STATES } from "@divineruin/shared";
import type { MixingSettings } from "./mixing";
import { SOUNDSCAPE_BEDS } from "@/generated/media";
import { knownBundledMusicStates, lookupMusic } from "./music-registry";
import { knownSoundNames, lookupSound } from "./sound-registry";
import {
  knownSoundscapeNames,
  knownTextureNames,
  lookupSoundscape,
  lookupTexture,
} from "./soundscape-registry";

packAcceptanceFile();

type BundledRow = {
  id: string;
  asset: string;
  delivery: "bundled" | "remote";
  kind: "sfx" | "texture" | "soundscape" | "music";
  loop: boolean;
  duration_ms: number;
  mixing?: MixingSettings;
  bed?: string;
  textures: {
    texture_id: string;
    min_interval: number;
    max_interval: number;
    volume_scale: number;
  }[];
};

const rows = (await Bun.file(packFile("audio_manifest.json")).json()) as BundledRow[];
type AssetRow = Pick<BundledRow, "id" | "asset" | "delivery">;
const aliases = (
  await Promise.all(
    ["combat_sounds", "action_sounds"].map(
      (file) => Bun.file(packFile(`${file}.json`)).json() as Promise<AssetRow[]>,
    ),
  )
).flat();
const source = (row: AssetRow) =>
  expect.stringMatching(
    `/${row.delivery === "remote" ? "games/divineruin/" : ""}${row.asset}$`,
  ) as unknown as number;

test("bundled media rows resolve to their files and playback settings", () => {
  const idsByKind = {
    texture: knownTextureNames(),
    soundscape: knownSoundscapeNames(),
    music: knownBundledMusicStates(),
  };
  for (const kind of ["texture", "soundscape", "music"] as const) {
    expect([...idsByKind[kind]].sort()).toEqual(
      rows
        .filter((row) => row.kind === kind && row.delivery === "bundled")
        .map(({ id }) => id)
        .sort(),
    );
  }
  const sourceById = new Map(rows.map((row) => [row.id, source(row)]));
  const sfx = new Map(rows.filter(({ kind }) => kind === "sfx").map(({ id }) => [id, id]));
  for (const { id, asset } of aliases) sfx.set(id, asset);
  expect([...DEBUG_SFX].sort()).toEqual([...sfx.keys()].sort());
  expect([...DEBUG_SOUNDSCAPES].sort()).toEqual(
    rows
      .filter((row) => row.kind === "soundscape")
      .map(({ id }) => id)
      .sort(),
  );
  expect<Record<string, string | undefined>>(SOUNDSCAPE_BEDS).toEqual(
    Object.fromEntries(
      rows
        .filter((row) => row.kind === "soundscape" && row.delivery === "remote")
        .map(({ id, bed }) => [id, bed]),
    ),
  );
  expect([...knownSoundNames()].sort()).toEqual([...sfx.keys()].sort());
  for (const [id, asset] of sfx) expect(lookupSound(id)).toEqual(sourceById.get(asset)!);
  for (const row of rows) {
    if (row.kind === "texture") expect(lookupTexture(row.id)).toEqual(sourceById.get(row.id)!);
    if (row.kind === "music" && row.delivery === "bundled") {
      expect(lookupMusic(row.id)).toEqual({
        ...(row.mixing ? { mixing: row.mixing } : {}),
        asset: sourceById.get(row.id)!,
        loop: row.loop,
        durationMs: row.duration_ms,
      });
    }
    if (row.kind === "soundscape" && row.delivery === "bundled") {
      expect(lookupSoundscape(row.id)).toEqual({
        ...(row.mixing ? { mixing: row.mixing } : {}),
        asset: sourceById.get(row.id)!,
        textures: row.textures.map((texture) => ({
          asset: sourceById.get(texture.texture_id)!,
          minInterval: texture.min_interval,
          maxInterval: texture.max_interval,
          volumeScale: texture.volume_scale,
        })),
      });
    }
  }
  for (const cue of ["action_move", "action_travel", "action_begin_companion_errand"]) {
    expect(lookupSound(cue)).toBe(lookupTexture("footstep_stone"));
  }
});

test("authored music covers exactly the playable wire states", () => {
  expect(new Set(rows.filter(({ kind }) => kind === "music").map(({ id }) => id))).toEqual(
    new Set(MUSIC_STATES.filter((id) => id !== "silence")),
  );
});
