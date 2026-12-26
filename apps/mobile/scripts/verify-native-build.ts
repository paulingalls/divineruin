import { join, resolve } from "node:path";

import type { GateResult } from "../../../scripts/maestro-acceptance";
import {
  nativeArtifactName,
  NATIVE_BUILD_API_URL,
  NativeAppCache,
  requireCacheKey,
} from "./native-app-cache";
import appConfig from "../app.json";
import type { NativeDevice, NativePlatform } from "./native-device";
import { createNativeBuildDeps } from "./verify-native-build-runtime";

export interface CommandResult {
  exitCode: number | null;
  signal?: string;
}

export interface NativeBuildDeps {
  loadRootEnvironment: (repoRoot: string) => Promise<Record<string, string | undefined>>;
  requireNonemptyFile: (path: string) => Promise<void>;
  resolveDevice: (env: Record<string, string | undefined>, bundle: string) => Promise<NativeDevice>;
  probeBackend: (url: string) => Promise<void>;
  createWorkspace: (repoRoot: string) => Promise<string>;
  runCommand: (
    command: string[],
    cwd: string,
    env: Record<string, string | undefined>,
  ) => Promise<CommandResult>;
  requireGeneratedNativeProject: (mobileRoot: string, platform: NativePlatform) => Promise<void>;
  reservePort: () => Promise<number>;
  startMetro: (
    mobileRoot: string,
    port: number,
    env: Record<string, string | undefined>,
  ) => Promise<unknown>;
  waitForMetro: (process: unknown, port: number) => Promise<void>;
  runAcceptance: (env: Record<string, string | undefined>) => Promise<GateResult>;
  stopMetro: (process: unknown) => Promise<void>;
  removeWorkspace: (root: string, platform: NativePlatform) => Promise<void>;
}

export interface NativeBuildOptions {
  repoRoot: string;
  processEnv: Record<string, string | undefined>;
  deps: NativeBuildDeps;
  platform?: NativePlatform;
  prepared?: (env: Record<string, string | undefined>, device: NativeDevice) => Promise<void>;
}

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
  const { deps, repoRoot, platform = "ios" } = options;
  const bundle =
    platform === "ios" ? appConfig.expo.ios.bundleIdentifier : appConfig.expo.android.package;
  const fileEnv = await deps.loadRootEnvironment(repoRoot);
  const env = { ...fileEnv, ...options.processEnv };
  if (env.GAME_PACK_DIR) env.GAME_PACK_DIR = resolve(repoRoot, env.GAME_PACK_DIR);
  const apiUrl = required(env, "EXPO_PUBLIC_API_URL");
  const sourceMobile = join(repoRoot, "apps/mobile");

  await deps.requireNonemptyFile(join(sourceMobile, ".maestro/launch.yaml"));
  await deps.requireNonemptyFile(join(sourceMobile, ".maestro/auth-form.yaml"));

  let device: NativeDevice | undefined;
  let workspace: string | undefined;
  let metro: unknown;
  let failure: Error | undefined;
  try {
    device = await deps.resolveDevice(env, bundle);
    await device.boot();
    if (device.platform !== platform) throw new Error(`Expected a ${platform} device`);
    if (platform === "ios") env.IOS_SIMULATOR_UDID = device.id;
    else env.ANDROID_SERIAL = device.id;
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
    const keyFile = join(workspace, "native-app-key");
    await runChecked(
      deps,
      "native build fingerprint",
      ["bun", "--no-env-file", "scripts/native-app-cache.ts", platform, keyFile],
      mobileRoot,
      nativeEnv,
    );
    const key = requireCacheKey(await Bun.file(keyFile).text());
    const cache = new NativeAppCache(platform, undefined, nativeEnv, mobileRoot);
    const cachedApp = await cache.lookup(key);
    const port = await deps.reservePort();
    const output = join(workspace, "native-build");
    const artifact = nativeArtifactName(platform);
    const app =
      cachedApp ??
      (platform === "ios"
        ? join(output, artifact)
        : join(mobileRoot, "android/app/build/outputs/apk/debug", artifact));
    if (!cachedApp) {
      await runChecked(
        deps,
        "native prebuild",
        ["bun", "expo", "prebuild", "--clean", "--platform", platform, "--no-install"],
        mobileRoot,
        nativeEnv,
      );
      await deps.requireGeneratedNativeProject(mobileRoot, platform);
      if (platform === "ios") {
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
      } else {
        await runChecked(
          deps,
          "Android development build",
          [
            "./gradlew",
            ":app:assembleDebug",
            "--no-daemon",
            "-PreactNativeArchitectures=arm64-v8a",
            "-Pkotlin.compiler.execution.strategy=in-process",
            // In-process Kotlin uses the Gradle JVM's metaspace across all native modules.
            "-Dorg.gradle.jvmargs=-Xmx4096m -XX:MaxMetaspaceSize=1024m",
          ],
          join(mobileRoot, "android"),
          nativeEnv,
        );
      }
      await cache.validate(app);
    }
    await device.install(app);
    if (!(await device.isInstalled())) {
      throw new Error(`${bundle} is not installed on owned ${platform} device ${device.id}`);
    }

    const elapsed = ((performance.now() - startedAt) / 1000).toFixed(2);
    console.log(`Native app cache ${cachedApp ? "hit" : "miss"} ${key} installed in ${elapsed}s`);
    if (!cachedApp) await cache.publish(key, app);

    metro = await deps.startMetro(mobileRoot, port, env);
    await deps.waitForMetro(metro, port);
    if (platform === "android") await device.connect([port, Number(new URL(apiUrl).port)]);
    const appLaunchUrl = developmentClientUrl(port);
    if (!options.prepared) await device.openLink(appLaunchUrl);
    const acceptanceEnv = {
      ...env,
      REQUIRE_EMULATOR: "1",
      REQUIRE_BACKEND: "1",
      MAESTRO_APP_LAUNCH_URL: appLaunchUrl,
    };
    if (options.prepared) {
      await options.prepared(acceptanceEnv, device);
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
  const unreaped = [
    ...(await Promise.allSettled(metro ? [deps.stopMetro(metro)] : [])),
    ...(await Promise.allSettled(device ? [device.shutdown()] : [])),
    ...(await Promise.allSettled(workspace ? [deps.removeWorkspace(workspace, platform)] : [])),
  ].filter((outcome) => outcome.status === "rejected");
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
