import { join, resolve } from "node:path";

import type { GateResult } from "../../../scripts/maestro-acceptance";
import {
  NATIVE_APP_NAME,
  NATIVE_BUILD_API_URL,
  NativeAppCache,
  requireCacheKey,
  validateNativeApp,
} from "./native-app-cache";
import { createNativeBuildDeps } from "./verify-native-build-runtime";

export interface CommandResult {
  exitCode: number | null;
  signal?: string;
}

export interface NativeBuildDeps {
  loadRootEnvironment: (repoRoot: string) => Promise<Record<string, string | undefined>>;
  requireNonemptyFile: (path: string) => Promise<void>;
  resolveOwnedSimulator: (requestedUdid?: string) => Promise<string>;
  ensureSimulator: (udid: string) => Promise<void>;
  shutdownSimulator: (udid: string) => Promise<void>;
  probeBackend: (url: string) => Promise<void>;
  createWorkspace: (repoRoot: string) => Promise<string>;
  runCommand: (
    command: string[],
    cwd: string,
    env: Record<string, string | undefined>,
  ) => Promise<CommandResult>;
  requireGeneratedNativeProjects: (mobileRoot: string) => Promise<void>;
  isAppInstalled: (udid: string, bundleId: string) => Promise<boolean>;
  reservePort: () => Promise<number>;
  startMetro: (
    mobileRoot: string,
    port: number,
    env: Record<string, string | undefined>,
  ) => Promise<unknown>;
  waitForMetro: (process: unknown, port: number) => Promise<void>;
  runAcceptance: (env: Record<string, string | undefined>) => Promise<GateResult>;
  stopMetro: (process: unknown) => Promise<void>;
  removeWorkspace: (root: string) => Promise<void>;
}

export interface NativeBuildOptions {
  repoRoot: string;
  processEnv: Record<string, string | undefined>;
  deps: NativeBuildDeps;
  prepared?: (env: Record<string, string | undefined>) => Promise<void>;
}

const BUNDLE_ID = "com.divineruin.app";

function developmentClientUrl(port: number): string {
  const metroUrl = encodeURIComponent(`http://127.0.0.1:${port}`);
  return `exp+divineruin://expo-development-client/?url=${metroUrl}`;
}

function required(env: Record<string, string | undefined>, name: string): string {
  const value = env[name]?.trim();
  if (!value) throw new Error(`${name} is required for native verification`);
  return value;
}

async function runChecked(
  deps: NativeBuildDeps,
  name: string,
  command: string[],
  cwd: string,
  env: Record<string, string | undefined>,
): Promise<void> {
  let result: CommandResult;
  try {
    result = await deps.runCommand(command, cwd, env);
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    throw new Error(`${name} failed to start: ${message}`, { cause: error });
  }
  if (result.exitCode === null) {
    throw new Error(`${name} terminated by ${result.signal ?? "an unknown signal"}`);
  }
  if (result.exitCode !== 0) throw new Error(`${name} failed with exit status ${result.exitCode}`);
}

export async function runNativeBuild(options: NativeBuildOptions): Promise<void> {
  const startedAt = performance.now();
  const { deps, repoRoot } = options;
  const fileEnv = await deps.loadRootEnvironment(repoRoot);
  const env = { ...fileEnv, ...options.processEnv };
  if (env.GAME_PACK_DIR) env.GAME_PACK_DIR = resolve(repoRoot, env.GAME_PACK_DIR);
  const udid = await deps.resolveOwnedSimulator(env.IOS_SIMULATOR_UDID);
  env.IOS_SIMULATOR_UDID = udid;
  const apiUrl = required(env, "EXPO_PUBLIC_API_URL");
  const sourceMobile = join(repoRoot, "apps/mobile");

  await deps.requireNonemptyFile(join(sourceMobile, ".maestro/launch.yaml"));
  await deps.requireNonemptyFile(join(sourceMobile, ".maestro/auth-form.yaml"));

  let workspace: string | undefined;
  let metro: unknown;
  let failure: Error | undefined;
  try {
    await deps.ensureSimulator(udid);
    await deps.probeBackend(apiUrl);
    workspace = await deps.createWorkspace(repoRoot);
    const mobileRoot = join(workspace, "apps/mobile");
    await runChecked(
      deps,
      "dependency install",
      ["bun", "install", "--frozen-lockfile"],
      workspace,
      { ...env, BUN_INSTALL_CACHE_DIR: join(workspace, ".bun-cache") },
    );
    const nativeEnv = { ...env, EXPO_PUBLIC_API_URL: NATIVE_BUILD_API_URL };
    const platform = "ios";
    const keyFile = join(workspace, "native-app-key");
    await runChecked(
      deps,
      "native build fingerprint",
      ["bun", "--no-env-file", "scripts/native-app-cache.ts", platform, keyFile],
      mobileRoot,
      nativeEnv,
    );
    const key = requireCacheKey(await Bun.file(keyFile).text());
    const cache = new NativeAppCache(platform);
    const cachedApp = await cache.lookup(key);
    const port = await deps.reservePort();
    const output = join(workspace, "native-build");
    const app = cachedApp ?? join(output, NATIVE_APP_NAME);
    if (!cachedApp) {
      await runChecked(
        deps,
        "native prebuild",
        ["bun", "expo", "prebuild", "--clean", "--platform", "all", "--no-install"],
        mobileRoot,
        nativeEnv,
      );
      await deps.requireGeneratedNativeProjects(mobileRoot);
      // Generic builds avoid Expo's device launcher and its default dev server.
      await runChecked(
        deps,
        "iOS development build",
        [
          "bun",
          "expo",
          "run:ios",
          "--device",
          "generic",
          "--output",
          output,
          "--port",
          String(port),
        ],
        mobileRoot,
        nativeEnv,
      );
      await validateNativeApp(app);
    }
    await runChecked(
      deps,
      "iOS development app install",
      ["xcrun", "simctl", "install", udid, app],
      mobileRoot,
      env,
    );
    if (!(await deps.isAppInstalled(udid, BUNDLE_ID))) {
      throw new Error(`${BUNDLE_ID} is not installed on requested simulator ${udid}`);
    }

    const elapsed = ((performance.now() - startedAt) / 1000).toFixed(2);
    console.log(`Native app cache ${cachedApp ? "hit" : "miss"} ${key} installed in ${elapsed}s`);
    if (!cachedApp) await cache.publish(key, app);

    metro = await deps.startMetro(mobileRoot, port, env);
    await deps.waitForMetro(metro, port);
    const appLaunchUrl = developmentClientUrl(port);
    if (!options.prepared) {
      await runChecked(
        deps,
        "app launch",
        ["xcrun", "simctl", "openurl", udid, appLaunchUrl],
        mobileRoot,
        env,
      );
    }
    const acceptanceEnv = {
      ...env,
      REQUIRE_EMULATOR: "1",
      REQUIRE_BACKEND: "1",
      IOS_SIMULATOR_UDID: udid,
      MAESTRO_APP_LAUNCH_URL: appLaunchUrl,
    };
    if (options.prepared) {
      await options.prepared(acceptanceEnv);
    } else {
      const acceptance = await deps.runAcceptance(acceptanceEnv);
      if (!acceptance.maestroInvoked) throw new Error("Maestro acceptance was not invoked");
      if (acceptance.exitCode !== 0) {
        throw new Error(`Maestro acceptance failed with exit status ${acceptance.exitCode}`);
      }
    }
  } catch (error) {
    failure = error instanceof Error ? error : new Error(String(error));
  }

  // Each reap gets a chance to finish even if another fails, and cleanup errors
  // must preserve any earlier verification failure.
  const unreaped = (
    await Promise.allSettled([
      metro ? deps.stopMetro(metro) : Promise.resolve(),
      workspace ? deps.removeWorkspace(workspace) : Promise.resolve(),
      deps.shutdownSimulator(udid),
    ])
  ).filter((outcome) => outcome.status === "rejected");
  if (unreaped.length > 0) {
    throw new AggregateError(
      [...(failure ? [failure] : []), ...unreaped.map((outcome) => outcome.reason as unknown)],
      "native verification left owned resources behind",
    );
  }
  if (failure) throw failure;
}

if (import.meta.main) {
  const repoRoot = join(import.meta.dir, "../../..");
  await runNativeBuild({
    repoRoot,
    processEnv: process.env,
    deps: createNativeBuildDeps(repoRoot),
  });
}
