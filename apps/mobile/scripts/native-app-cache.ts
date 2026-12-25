import { constants } from "node:fs";
import { access, cp, lstat, mkdir, mkdtemp, readdir, rename, rm, utimes } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";

export const NATIVE_BUILD_API_URL = "https://native.invalid";
export const NATIVE_APP_NAME = "divineruin.app";
const CACHE_FORMAT = 1;
const MAX_ENTRIES = 5;
const STALE_STAGE_MS = 24 * 60 * 60 * 1000;
const KEY_PATTERN = /^[a-f0-9]{64}$/;
const STAGE_PREFIX = ".staging-";

type Platform = "ios";

function errorCode(error: unknown): string | undefined {
  return (error as NodeJS.ErrnoException).code;
}

async function metadata(path: string) {
  try {
    return await lstat(path);
  } catch (error) {
    if (errorCode(error) === "ENOENT") return undefined;
    throw error;
  }
}

async function requireDirectory(path: string): Promise<void> {
  if (!(await metadata(path))?.isDirectory()) throw new Error(`Expected a directory at ${path}`);
}

function requirePlatform(platform: string | undefined): asserts platform is Platform {
  if (platform !== "ios") throw new Error(`Unsupported native cache platform: ${platform}`);
}

export function requireCacheKey(key: string): string {
  if (!KEY_PATTERN.test(key)) throw new Error("Invalid native app cache key");
  return key;
}

async function capture(command: string[]): Promise<string> {
  const child = Bun.spawn(command, { stdout: "pipe", stderr: "pipe" });
  const [code, out, err] = await Promise.all([
    child.exited,
    new Response(child.stdout).text(),
    new Response(child.stderr).text(),
  ]);
  if (code !== 0) throw new Error(`${command[0]} failed (exit ${code}): ${err.trim()}`);
  return out.trim();
}

export async function validateNativeApp(app: string): Promise<void> {
  await requireDirectory(app);
  const info = join(app, "Info.plist");
  if (!(await metadata(info))?.isFile()) throw new Error(`Missing app Info.plist: ${info}`);
  const executable = await capture([
    "plutil",
    "-extract",
    "CFBundleExecutable",
    "raw",
    "-o",
    "-",
    info,
  ]);
  if (!/^[\w-]+$/.test(executable)) throw new Error(`Invalid CFBundleExecutable in ${info}`);
  const binary = join(app, executable);
  if (!(await metadata(binary))?.isFile()) throw new Error(`Missing app executable: ${binary}`);
  await access(binary, constants.X_OK);
  await capture(["codesign", "--verify", "--deep", "--strict", app]);
}

export class NativeAppCache {
  private readonly platformRoot: string;

  constructor(
    platform: Platform,
    private readonly root = join(homedir(), "Library/Caches/divineruin-native"),
  ) {
    requirePlatform(platform);
    this.platformRoot = join(root, platform);
  }

  private async prepare(): Promise<void> {
    await mkdir(this.root, { recursive: true });
    await requireDirectory(this.root);
    await mkdir(this.platformRoot, { recursive: true });
    await requireDirectory(this.platformRoot);
  }

  async lookup(key: string): Promise<string | undefined> {
    await this.prepare();
    const entry = join(this.platformRoot, requireCacheKey(key));
    const stat = await metadata(entry);
    if (!stat) return undefined;
    const app = join(entry, NATIVE_APP_NAME);
    try {
      if (!stat.isDirectory()) throw new Error("Entry is not a directory");
      await validateNativeApp(app);
      const now = new Date();
      await utimes(entry, now, now);
      return app;
    } catch (error) {
      throw new Error(`Invalid native app cache entry. Delete ${entry}: ${String(error)}`, {
        cause: error,
      });
    }
  }

  async publish(key: string, app: string): Promise<void> {
    await this.prepare();
    const entry = join(this.platformRoot, requireCacheKey(key));
    const stage = await mkdtemp(join(this.root, STAGE_PREFIX));
    try {
      await cp(app, join(stage, NATIVE_APP_NAME), {
        recursive: true,
        verbatimSymlinks: true,
      });
      const now = new Date();
      await utimes(stage, now, now);
      try {
        await rename(stage, entry);
      } catch (error) {
        if (errorCode(error) !== "ENOTEMPTY" && errorCode(error) !== "EEXIST") throw error;
        await requireDirectory(entry);
        await requireDirectory(join(entry, NATIVE_APP_NAME));
        await utimes(entry, now, now);
      }
    } finally {
      await rm(stage, { recursive: true, force: true });
    }
    await this.prune();
  }

  private async prune(): Promise<void> {
    const entries = [];
    for (const name of await readdir(this.platformRoot)) {
      if (!KEY_PATTERN.test(name)) continue;
      const path = join(this.platformRoot, name);
      const stat = await metadata(path);
      if (stat?.isDirectory()) entries.push({ path, usedAt: stat.mtimeMs });
    }
    entries.sort((left, right) => right.usedAt - left.usedAt);
    for (const { path, usedAt } of entries.slice(MAX_ENTRIES)) {
      const stat = await metadata(path);
      if (stat?.isDirectory() && stat.mtimeMs === usedAt) {
        await rm(path, { recursive: true, force: true });
      }
    }

    const staleBefore = Date.now() - STALE_STAGE_MS;
    for (const name of await readdir(this.root)) {
      if (!/^\.staging-[A-Za-z0-9]{6}$/.test(name)) continue;
      const path = join(this.root, name);
      const stat = await metadata(path);
      if (stat?.isDirectory() && stat.mtimeMs < staleBefore) {
        await rm(path, { recursive: true, force: true });
      }
    }
  }
}

if (import.meta.main) {
  const [, , platform, output] = process.argv;
  requirePlatform(platform);
  if (!output) throw new Error("A native cache key output path is required");
  const { createFingerprintAsync, SourceSkips } = await import("@expo/fingerprint");
  // Expo's default preset ignores app versions and hashes a package by name and version only.
  const fingerprint = await createFingerprintAsync(process.cwd(), {
    platforms: [platform],
    sourceSkips: SourceSkips.AutolinkingConfigPaths,
    nativeModuleSourceType: "files",
    configPluginSourceType: "files",
  });
  const xcode = await capture(["xcodebuild", "-version"]);
  if (!fingerprint.hash || !xcode)
    throw new Error("Missing native build fingerprint or Xcode version");
  const input = [
    CACHE_FORMAT,
    platform,
    fingerprint.hash,
    xcode,
    process.env.NATIVE_BUILD_RUN_ID || null,
  ];
  await Bun.write(
    output,
    new Bun.CryptoHasher("sha256").update(JSON.stringify(input)).digest("hex"),
  );
}
