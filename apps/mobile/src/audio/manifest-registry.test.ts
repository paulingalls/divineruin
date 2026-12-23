import { packAcceptanceFile, packFile } from "../../../../packages/shared/fixtures/pack-file";
import { expect, test } from "bun:test";
import { resolveLocationArt } from "@/constants/location-art-registry";
import { knownMusicStates, lookupMusic } from "./music-registry";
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
  kind: "sfx" | "texture" | "soundscape" | "music";
  status: "bundled" | "owed";
  loop: boolean;
  duration_ms: number;
  textures: {
    texture_id: string;
    min_interval: number;
    max_interval: number;
    volume_scale: number;
  }[];
};

const rows = (await Bun.file(packFile("audio_manifest.json")).json()) as BundledRow[];
const bundled = rows.filter((row) => row.status === "bundled");
type AssetRow = Pick<BundledRow, "id" | "asset">;
const aliases = (
  await Promise.all(
    ["combat_sounds", "action_sounds"].map(
      (file) => Bun.file(packFile(`${file}.json`)).json() as Promise<AssetRow[]>,
    ),
  )
).flat();
const art = (await Bun.file(packFile("location_art.json")).json()) as AssetRow[];
const source = (asset: string) => expect.stringMatching(`/${asset}$`) as unknown as number;

test("bundled media rows resolve to their files and playback settings", () => {
  const idsByKind = {
    texture: knownTextureNames(),
    soundscape: knownSoundscapeNames(),
    music: knownMusicStates(),
  };
  for (const kind of ["texture", "soundscape", "music"] as const) {
    expect([...idsByKind[kind]].sort()).toEqual(
      bundled
        .filter((row) => row.kind === kind)
        .map(({ id }) => id)
        .sort(),
    );
  }
  const sourceById = new Map(bundled.map((row) => [row.id, source(row.asset)]));
  const sfx = new Map(bundled.filter(({ kind }) => kind === "sfx").map(({ id }) => [id, id]));
  for (const { id, asset } of aliases) sfx.set(id, asset);
  expect([...knownSoundNames()].sort()).toEqual([...sfx.keys()].sort());
  for (const [id, asset] of sfx) expect(lookupSound(id)).toEqual(sourceById.get(asset)!);
  for (const row of bundled) {
    if (row.kind === "texture") expect(lookupTexture(row.id)).toEqual(sourceById.get(row.id)!);
    if (row.kind === "music") {
      expect(lookupMusic(row.id)).toEqual({
        asset: sourceById.get(row.id)!,
        loop: row.loop,
        durationMs: row.duration_ms,
      });
    }
    if (row.kind === "soundscape") {
      expect(lookupSoundscape(row.id)).toEqual({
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
  for (const row of art) expect(resolveLocationArt(row.id)).toEqual(source(row.asset));
  for (const cue of ["action_move", "action_travel", "action_begin_companion_errand"]) {
    expect(lookupSound(cue)).toBe(lookupTexture("footstep_stone"));
  }
});
