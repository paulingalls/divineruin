import { cp, mkdir, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import type { OwnedProcesses } from "./native-transport-processes";

const NEW_LOOP = "market_release_probe";

export async function applyNativeMediaRelease(
  scope: OwnedProcesses,
  root: string,
  results: string,
  env: Record<string, string>,
) {
  const scratch = await mkdtemp(join(tmpdir(), "divineruin-media-release-"));
  try {
    for (const dir of ["content", "media"]) {
      await cp(join(root, "games/divineruin", dir), join(scratch, dir), { recursive: true });
    }
    const audioPath = join(scratch, "content/audio_manifest.json");
    type AudioRow = { id: string; asset: string; sha256: string; size_bytes: number };
    const audio = (await Bun.file(audioPath).json()) as AudioRow[];
    const base = audio.find(({ id }) => id === "still_meadow");
    if (!base) throw new Error("Native release probe needs the distinct meadow asset");
    const row = {
      ...base,
      id: NEW_LOOP,
      asset: `media/sounds/soundscapes/${NEW_LOOP}.mp3`,
      bed: "rural_town_uneasy",
    };
    await mkdir(dirname(join(scratch, row.asset)), { recursive: true });
    await cp(join(scratch, base.asset), join(scratch, row.asset));
    await Bun.write(audioPath, JSON.stringify([...audio, row]));

    const locationPath = join(scratch, "content/locations.json");
    const locations = (await Bun.file(locationPath).json()) as {
      id: string;
      ambient_sounds?: string;
      ambient_sounds_night?: string;
    }[];
    const market = locations.find(({ id }) => id === "accord_market_square");
    if (!market) throw new Error("Native media release needs the authored market location");
    market.ambient_sounds = row.id;
    market.ambient_sounds_night = row.id;
    await Bun.write(locationPath, JSON.stringify(locations));

    const apply = scope.spawn(
      ["uv", "run", "--frozen", "--project", "scripts", "python", "scripts/seed_content.py"],
      {
        cwd: root,
        env: { ...env, GAME_PACK_DIR: scratch, SEED_PRODUCTION: "0", CONTENT_RELEASE: "" },
        capture: true,
      },
    );
    const [status] = await Promise.all([
      scope.wait(apply.exited),
      Bun.write(join(results, "native-media-apply.log"), apply.stdout!),
      Bun.write(join(results, "native-media-apply-error.log"), apply.stderr!),
    ]);
    if (status !== 0)
      throw new Error("Applying the new native media row failed. See native-media-apply logs");
    return row;
  } finally {
    await rm(scratch, { recursive: true, force: true });
  }
}
