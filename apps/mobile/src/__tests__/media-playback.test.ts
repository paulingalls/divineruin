import { expect, jest, test } from "bun:test";
import { mkdir, mkdtemp, realpath, rm } from "fs/promises";
import { tmpdir } from "os";
import { dirname, join, resolve } from "path";
import { packFile } from "../../../../packages/shared/fixtures/pack-file";

const CHILD = "DIVINERUIN_MEDIA_PLAYBACK_CHILD";
const root = resolve(import.meta.dir, "../../../..");
const mobile = join(root, "apps/mobile");

if (process.env[CHILD]) {
  const { mockPlayers } = await import("./audio-player.mock");
  const texture = "apps/mobile/assets/sounds/textures/water_drip.mp3";
  const bed = "apps/mobile/assets/sounds/soundscapes/scratch_bed.mp3";
  test("a generated scratch row starts a loop and plays its texture at the authored gain", async () => {
    const scratch = await mkdtemp(join(await realpath(tmpdir()), "media-playback-"));
    try {
      const pack = join(scratch, "content");
      await mkdir(pack, { recursive: true });
      for (const catalog of ["action_sounds", "combat_sounds", "location_art"]) {
        await Bun.write(join(pack, `${catalog}.json`), "[]");
      }
      const rows = (await Bun.file(packFile("audio_manifest.json")).json()) as {
        id: string;
        asset?: string;
      }[];
      const originalBed = rows.find((row) => row.id === "harbor_quiet");
      const originalTexture = rows.find((row) => row.asset === texture);
      if (!originalBed?.asset || !originalTexture)
        throw new Error("Fixture needs a bed and a texture");
      for (const [from, to] of [
        [originalBed.asset, bed],
        [texture, texture],
      ] as const) {
        await mkdir(dirname(join(scratch, to)), { recursive: true });
        await Bun.write(join(scratch, to), Bun.file(join(root, from)));
      }
      await Bun.write(
        join(pack, "audio_manifest.json"),
        JSON.stringify([
          originalTexture,
          {
            ...originalBed,
            id: "scratch_bed",
            asset: bed,
            textures: [
              {
                texture_id: "water_drip",
                min_interval: 0.1,
                max_interval: 0.1,
                volume_scale: 0.37,
              },
            ],
          },
        ]),
      );
      const generated = Bun.spawnSync(
        ["bun", "scripts/generate-media-registry.ts", "--root", scratch],
        { cwd: root, env: { ...process.env, GAME_PACK_DIR: scratch } },
      );
      expect(generated.stderr.toString()).toBe("");
      expect(generated.exitCode).toBe(0);
      Bun.plugin({
        name: "scratch media registry",
        setup(builder) {
          builder.onResolve({ filter: /^@\/generated\/media$/ }, () => ({
            path: join(scratch, "apps/mobile/src/generated/media.ts"),
          }));
        },
      });

      const { transitionToSoundscape, _resetForTesting } =
        await import("@/audio/soundscape-player");
      const { getEffectiveVolume } = await import("@/audio/volume");
      jest.useFakeTimers();
      try {
        transitionToSoundscape("scratch_bed");
        expect(mockPlayers).toHaveLength(1);
        expect(mockPlayers[0]).toMatchObject({
          source: join(scratch, bed),
          loop: true,
          playCalls: 1,
        });
        jest.advanceTimersByTime(99);
        expect(mockPlayers).toHaveLength(1);
        jest.advanceTimersByTime(1);
        expect(mockPlayers).toHaveLength(2);
        expect(mockPlayers[1]).toMatchObject({
          source: join(scratch, texture),
          loop: false,
          playCalls: 1,
        });
        expect(mockPlayers[1].volume).toBeCloseTo(getEffectiveVolume("effects") * 0.37);
      } finally {
        _resetForTesting();
        jest.useRealTimers();
      }
    } finally {
      await rm(scratch, { recursive: true, force: true });
    }
  });
} else {
  test("scratch registry is played in an isolated Bun process", () => {
    const run = Bun.spawnSync(["bun", "test", import.meta.path], {
      cwd: mobile,
      env: { ...process.env, [CHILD]: "1" },
    });
    if (run.exitCode !== 0) throw new Error(run.stdout.toString() + run.stderr.toString());
  });
}
