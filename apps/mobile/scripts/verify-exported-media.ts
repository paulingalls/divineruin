import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, relative } from "node:path";
import type { OwnedProcesses } from "./native-transport-processes";

type Asset = { files: string[]; fileHashes: string[] };
type Row = { id: string; asset: string; kind: string; delivery: string; sha256: string };

async function digest(path: string): Promise<string> {
  return new Bun.CryptoHasher("sha256").update(await Bun.file(path).arrayBuffer()).digest("hex");
}

export async function verifyExportedMedia(root: string, output: string): Promise<string[]> {
  const content = async (name: string): Promise<Row[]> =>
    (await Bun.file(join(root, "games/divineruin/content", name)).json()) as Row[];
  const [audio, art, combat, action] = await Promise.all([
    content("audio_manifest.json"),
    content("location_art.json"),
    content("combat_sounds.json"),
    content("action_sounds.json"),
  ]);
  const bundled = [...audio, ...art].filter(({ delivery }) => delivery === "bundled");
  const forbidden = new Set(
    [...audio, ...art].filter(({ delivery }) => delivery === "remote").map(({ sha256 }) => sha256),
  );
  const beds = bundled.filter(({ kind }) => kind === "soundscape");
  const music = bundled.filter(({ kind }) => kind === "music");
  if (beds.length !== 3 || music.length !== 1 || music.at(0)?.id !== "title")
    throw new Error("Expected three bundled beds and the title track");

  const loading = "apps/mobile/assets/images/locations/loading_abstract.png";
  const expected = new Map(bundled.map(({ asset, sha256 }) => [asset, sha256]));
  expected.set(loading, await digest(join(root, loading)));
  const assets = Object.values(
    (await Bun.file(join(output, "assetmap.json")).json()) as Record<string, Asset>,
  );
  const exported = new Map<string, string>();
  for (const { files, fileHashes } of assets) {
    if (files.length !== fileHashes.length) throw new Error("Invalid iOS asset map");
    for (const [index, file] of files.entries()) {
      const path = relative(root, file);
      const hash = fileHashes.at(index);
      if (hash === undefined) throw new Error(`Missing asset hash for ${path}`);
      const sha256 = await digest(join(output, "assets", hash));
      if (forbidden.has(sha256)) throw new Error(`Remote media in the iOS export: ${path}`);
      if (
        /^(apps\/mobile\/assets|games\/divineruin\/media)\/(sounds|images\/locations)\//.test(
          path,
        ) &&
        !expected.has(path)
      )
        throw new Error(`Unlisted game asset in the iOS export: ${path}`);
      exported.set(path, sha256);
    }
  }
  for (const [path, sha256] of expected) {
    if (exported.get(path) !== sha256)
      throw new Error(`Missing or different exported bytes: ${path}`);
  }

  const registry = Bun.spawnSync(["bun", "scripts/emit-audio-registry-keys.ts"], {
    cwd: join(root, "apps/mobile"),
  });
  if (registry.exitCode !== 0) throw new Error(registry.stderr.toString());
  const { sound } = JSON.parse(registry.stdout.toString()) as { sound: Record<string, string> };
  const stems = new Map(bundled.map((row) => [row.id, row]));
  for (const { id, asset } of [...combat, ...action]) {
    const stem = stems.get(asset);
    const source = sound[id];
    if (
      !stem ||
      typeof source !== "string" ||
      relative(root, source) !== stem.asset ||
      exported.get(stem.asset) !== stem.sha256
    )
      throw new Error(`Unexpected exported target for ${id}: ${source}`);
  }
  return [...expected.keys()].sort();
}

export async function exportAndVerifyMedia(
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
    await Bun.write(
      join(results, "media-export-assetmap.json"),
      Bun.file(join(output, "assetmap.json")),
    );
    const files = await verifyExportedMedia(root, output);
    await Bun.write(join(results, "media-export-verified.json"), JSON.stringify(files, null, 2));
    console.log(`Native iOS export verified ${files.length} game files`);
  } finally {
    await rm(output, { recursive: true, force: true });
  }
}
