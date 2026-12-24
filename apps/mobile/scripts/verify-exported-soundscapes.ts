import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { OwnedProcesses } from "./native-transport-processes";

type Asset = { name: string; files: string[]; fileHashes: string[] };
type Row = { id: string; kind: string; delivery: string; sha256: string };

export async function verifyExportedSoundscapes(root: string, output: string) {
  const manifest = (await Bun.file(
    join(root, "games/divineruin/content/audio_manifest.json"),
  ).json()) as Row[];
  const soundscapes = manifest.filter(({ kind }) => kind === "soundscape");
  const bundled = soundscapes.filter(({ delivery }) => delivery === "bundled");
  const forbidden = new Set(
    soundscapes.filter(({ delivery }) => delivery === "remote").map(({ sha256 }) => sha256),
  );
  if (bundled.length !== 3) throw new Error("Export verification expects the three authored beds");
  const assets = Object.values(
    (await Bun.file(join(output, "assetmap.json")).json()) as Record<string, Asset>,
  );
  const observed = assets.filter(({ files }) =>
    files.some((file) => file.includes("/soundscapes/")),
  );
  const expectedIds = bundled.map(({ id }) => id).sort();
  if (JSON.stringify(observed.map(({ name }) => name).sort()) !== JSON.stringify(expectedIds))
    throw new Error(
      `Expected bundled beds ${expectedIds.join(", ")}; found ${observed.map(({ name }) => name).join(", ")}`,
    );

  const files = new Map<string, string>();
  for (const asset of assets) {
    for (const hash of asset.fileHashes) {
      if (files.has(hash)) continue;
      const bytes = await Bun.file(join(output, "assets", hash)).arrayBuffer();
      const digest = new Bun.CryptoHasher("sha256").update(bytes).digest("hex");
      if (forbidden.has(digest))
        throw new Error(`A remote soundscape is in the iOS export: ${asset.name}`);
      files.set(hash, digest);
    }
  }
  for (const { id, sha256 } of bundled) {
    const asset = observed.find(({ name }) => name === id)!;
    if (!asset.fileHashes.some((hash) => files.get(hash) === sha256))
      throw new Error(`Exported bed has different bytes: ${id}`);
  }
  return expectedIds;
}

export async function exportAndVerifySoundscapes(
  scope: OwnedProcesses,
  root: string,
  results: string,
  env: Record<string, string>,
): Promise<void> {
  const output = await mkdtemp(join(tmpdir(), "divineruin-media-export-"));
  try {
    const child = scope.spawn(
      [
        "bun",
        "expo",
        "export",
        "--platform",
        "ios",
        "--dump-assetmap",
        "--output-dir",
        output,
        "--max-workers",
        "3",
      ],
      {
        cwd: join(root, "apps/mobile"),
        env: { ...env, EXPO_OFFLINE: "1", EXPO_NO_TELEMETRY: "1" },
        capture: true,
      },
    );
    const [status] = await Promise.all([
      scope.wait(child.exited),
      Bun.write(join(results, "media-export.log"), child.stdout!),
      Bun.write(join(results, "media-export-error.log"), child.stderr!),
    ]);
    if (status !== 0) throw new Error("iOS Expo export failed. See the media export logs");
    const beds = await verifyExportedSoundscapes(root, output);
    await Bun.write(
      join(results, "media-export-assetmap.json"),
      Bun.file(join(output, "assetmap.json")),
    );
    console.log(`Native iOS export beds: ${beds.join(", ")}`);
  } finally {
    await rm(output, { recursive: true, force: true });
  }
}
