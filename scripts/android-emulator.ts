// Create (once) and boot the project's standard Android emulator.
//
// One lightweight AVD for everyone: API 36 (the app's compileSdk), Google APIs
// without the Play Store, 4 GB RAM. The settings are re-applied on every run,
// so hand edits in Android Studio can't drift it back to the 2 GB defaults
// that leave System UI unresponsive. After boot, animations are switched off
// (faster, steadier Maestro) and the virtual mic is wired to the host's
// microphone so you can talk to the DM. The emulator resets that on every boot.
//
//   bun run android:emulator
import { existsSync } from "node:fs";
import { mkdir } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";

export const AVD_NAME = "divineruin-api36";
const API_LEVEL = 36;
const DEVICE_PROFILE = "medium_phone";
const BOOT_TIMEOUT_MS = 5 * 60_000;

export const AVD_SETTINGS: Record<string, string> = {
  "hw.ramSize": "4096",
  "vm.heapSize": "512",
  "hw.cpu.ncore": "4",
  "hw.gpu.enabled": "yes",
  "hw.gpu.mode": "host",
  "hw.keyboard": "yes",
  "PlayStore.enabled": "false",
  "disk.dataPartition.size": "6G",
  "hw.audioInput": "yes",
};

const ANIMATION_SCALES = [
  "window_animation_scale",
  "transition_animation_scale",
  "animator_duration_scale",
];

export function systemImage(arch: string): string {
  const abi = { x64: "x86_64", arm64: "arm64-v8a" }[arch];
  if (!abi) throw new Error(`Unsupported host architecture: ${arch}`);
  return `system-images;android-${API_LEVEL};google_apis;${abi}`;
}

// Rewrite `key=value` lines in an AVD config.ini, appending keys it lacks.
export function applyConfig(text: string, settings: Record<string, string>): string {
  const pending = new Map(Object.entries(settings));
  const lines = text.split("\n");
  if (lines.at(-1) === "") lines.pop();
  const out = lines.map((line) => {
    const key = line.split("=")[0]!.trim();
    const value = pending.get(key);
    if (value === undefined) return line;
    pending.delete(key);
    return `${key}=${value}`;
  });
  for (const [key, value] of pending) out.push(`${key}=${value}`);
  return out.join("\n") + "\n";
}

// `emulator -list-avds` can interleave log lines; keep only bare AVD names.
export function parseAvdNames(raw: string): string[] {
  return raw
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => /^[\w.-]+$/.test(line));
}

export function sdkTools(androidHome: string) {
  return {
    sdkmanager: `${androidHome}/cmdline-tools/latest/bin/sdkmanager`,
    avdmanager: `${androidHome}/cmdline-tools/latest/bin/avdmanager`,
    emulator: `${androidHome}/emulator/emulator`,
    adb: `${androidHome}/platform-tools/adb`,
  };
}

export type AndroidEnv = Record<string, string | undefined>;

export async function androidCommand(
  command: string[],
  env: AndroidEnv,
  stdin?: string,
  timeout?: number,
): Promise<string> {
  const child = Bun.spawn(command, {
    env,
    timeout,
    stdin: stdin === undefined ? "ignore" : new Blob([stdin]),
    stdout: "pipe",
    stderr: "pipe",
  });
  const [stdout, stderr, exit] = await Promise.all([
    new Response(child.stdout).text(),
    new Response(child.stderr).text(),
    child.exited,
  ]);
  if (exit !== 0)
    throw new Error(`${command[0]} exited ${exit}: ${stderr.trim() || stdout.trim()}`);
  return [stdout.trimEnd(), stderr.trimEnd()].filter(Boolean).join("\n");
}

export function androidPaths(source: AndroidEnv) {
  const home = source.ANDROID_HOME || join(homedir(), "Library/Android/sdk");
  const userHome = join(homedir(), ".android");
  return {
    ANDROID_HOME: home,
    ANDROID_SDK_ROOT: home,
    ANDROID_USER_HOME: userHome,
    ANDROID_AVD_HOME: join(userHome, "avd"),
  };
}

export async function androidEnvironment(source: AndroidEnv): Promise<AndroidEnv> {
  const paths = androidPaths(source);
  const home = paths.ANDROID_HOME;
  const java =
    source.JAVA_HOME ||
    (await androidCommand(["/usr/libexec/java_home", "-F", "-v", "17"], source)).trim();
  if (!(await Bun.file(sdkTools(home).adb).exists()))
    throw new Error(`ANDROID_HOME has no platform-tools/adb: ${home}`);
  if (!(await Bun.file(join(java, "bin/java")).exists()))
    throw new Error(`JAVA_HOME has no bin/java: ${java}`);
  return {
    ...source,
    ...paths,
    JAVA_HOME: java,
    PATH: `${home}/platform-tools:${source.PATH ?? ""}`,
  };
}

// Serial of the running emulator for this AVD, if any.
async function runningSerial(
  adb: string,
  run: (argv: string[]) => Promise<string>,
): Promise<string | undefined> {
  const serials = [...(await run([adb, "devices"])).matchAll(/^(emulator-\d+)\s+device$/gm)].map(
    (m) => m[1]!,
  );
  for (const serial of serials) {
    const name = (await run([adb, "-s", serial, "emu", "avd", "name"])).split("\n")[0]!.trim();
    if (name === AVD_NAME) return serial;
  }
  return undefined;
}

async function waitForBoot(adb: string, run: (argv: string[]) => Promise<string>): Promise<string> {
  const deadline = Date.now() + BOOT_TIMEOUT_MS;
  while (Date.now() < deadline) {
    const serial = await runningSerial(adb, run).catch(() => undefined);
    if (serial) {
      const booted = await run([adb, "-s", serial, "shell", "getprop", "sys.boot_completed"]).catch(
        () => "",
      );
      if (booted.trim() === "1") return serial;
    }
    await Bun.sleep(2000);
  }
  throw new Error(`${AVD_NAME} did not finish booting within ${BOOT_TIMEOUT_MS / 60_000} minutes`);
}

export async function prepareAvd(
  env: AndroidEnv,
  name: string,
  arch: string,
  execute = androidCommand,
): Promise<void> {
  const androidHome = env.ANDROID_HOME!;
  const tools = sdkTools(androidHome);
  const run = (command: string[], input?: string) => execute(command, env, input);
  if (!existsSync(tools.avdmanager)) {
    throw new Error(
      `Android SDK command-line tools not found at ${androidHome}/cmdline-tools/latest. ` +
        "Install them from Android Studio: Settings > Languages & Frameworks > Android SDK > " +
        'SDK Tools > "Android SDK Command-line Tools (latest)".',
    );
  }

  const avdHome = env.ANDROID_AVD_HOME!;
  await mkdir(avdHome, { recursive: true });
  const avds = parseAvdNames(await run([tools.emulator, "-list-avds"]));
  if (!avds.includes(name)) {
    const image = systemImage(arch);
    console.log(`Installing ${image}...`);
    await run([tools.sdkmanager, "--install", image], "y\n".repeat(20));
    console.log(`Creating ${name}...`);
    await run(
      [
        tools.avdmanager,
        "create",
        "avd",
        "-n",
        name,
        "-k",
        image,
        "-d",
        DEVICE_PROFILE,
        "-p",
        join(avdHome, `${name}.avd`),
      ],
      "no\n",
    );
  }

  const configPath = join(env.ANDROID_AVD_HOME!, `${name}.avd/config.ini`);
  const config = Bun.file(configPath);
  await Bun.write(config, applyConfig(await config.text(), AVD_SETTINGS));
}

export async function setAnimationScales(run: (args: string[]) => Promise<string>): Promise<void> {
  for (const scale of ANIMATION_SCALES)
    await run(["shell", "settings", "put", "global", scale, "0"]);
}

async function main(): Promise<void> {
  const env = await androidEnvironment(process.env);
  const tools = sdkTools(env.ANDROID_HOME!);
  const run = (command: string[]) => androidCommand(command, env);
  await prepareAvd(env, AVD_NAME, process.arch);
  if (await runningSerial(tools.adb, run).catch(() => undefined)) {
    console.log(`${AVD_NAME} is already running; settings apply on its next boot.`);
  } else {
    console.log(`Booting ${AVD_NAME}...`);
    Bun.spawn([tools.emulator, "-avd", AVD_NAME, "-no-boot-anim"], {
      env,
      stdin: "ignore",
      stdout: "ignore",
      stderr: "ignore",
    }).unref();
  }

  const serial = await waitForBoot(tools.adb, run);
  await setAnimationScales((args) => run([tools.adb, "-s", serial, ...args]));
  await run([tools.adb, "-s", serial, "emu", "avd", "hostmicon"]);
  console.log(`${AVD_NAME} is ready on ${serial} (animations off, host mic on).`);
}

if (import.meta.main) {
  main().catch((error: unknown) => {
    console.error(error instanceof Error ? error.message : String(error));
    process.exit(1);
  });
}
