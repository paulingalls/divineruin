import { expoStartEnv } from "./expo-start-env";
import {
  copyFile,
  cp,
  lstat,
  mkdir,
  mkdtemp,
  readFile,
  readdir,
  readlink,
  rm,
  stat,
  symlink,
} from "node:fs/promises";
import { createServer } from "node:net";
import { homedir, tmpdir } from "node:os";
import { dirname, isAbsolute, join } from "node:path";

import {
  createRealGateDeps,
  listSimulatorDevices,
  parseSimulatorDevices,
  requestedDeviceIsBooted,
  runGate,
  type SimulatorDevice,
} from "../../../scripts/maestro-acceptance";
import type { OwnedProcesses } from "./native-transport-processes";
import type { CommandResult, NativeBuildDeps } from "./verify-native-build";
import {
  createRealOwnedSimulatorDeps,
  lookupOwnedSimulator,
  resolveOwnedSimulator,
} from "./owned-simulator";

interface OwnedProcess {
  pid: number;
  exited: Promise<number | null>;
  kill(signal?: number | NodeJS.Signals): void;
}

function definedEnv(env: Record<string, string | undefined>): Record<string, string> {
  return Object.fromEntries(
    Object.entries(env).filter((entry): entry is [string, string] => entry[1] !== undefined),
  );
}

async function capture(command: string[], cwd?: string): Promise<string> {
  const child = Bun.spawn(command, { cwd, stdout: "pipe", stderr: "pipe" });
  const [stdout, stderr, exit] = await Promise.all([
    new Response(child.stdout).text(),
    new Response(child.stderr).text(),
    child.exited,
  ]);
  if (exit !== 0) throw new Error(`${command.join(" ")} failed: ${stderr.trim()}`);
  return stdout;
}

async function runCommand(
  command: string[],
  cwd: string,
  env: Record<string, string | undefined>,
): Promise<CommandResult> {
  const child = Bun.spawn(command, {
    cwd,
    env: definedEnv(env),
    stdout: "inherit",
    stderr: "inherit",
  });
  const exitCode = await child.exited;
  return {
    exitCode,
    signal: child.signalCode === null ? undefined : String(child.signalCode),
  };
}

function parseEnv(text: string): Record<string, string> {
  const env: Record<string, string> = {};
  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith("#")) continue;
    const match = line.match(/^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$/);
    const name = match?.at(1);
    const assignment = match?.at(2);
    if (!name || assignment === undefined)
      throw new Error("root .env contains an invalid assignment");
    let value = assignment.trim();
    if (
      value.length >= 2 &&
      ((value.startsWith('"') && value.endsWith('"')) ||
        (value.startsWith("'") && value.endsWith("'")))
    ) {
      value = value.slice(1, -1);
    }
    env[name] = value;
  }
  if (Object.keys(env).length === 0) throw new Error("root .env produced no variables");
  return env;
}

export function requiredSimulatorAction(
  devices: SimulatorDevice[],
  udid: string,
): "ready" | "boot" {
  const device = devices.find((candidate) => candidate.udid === udid);
  if (!device) throw new Error(`requested simulator is unknown: ${udid}`);
  if (device.isAvailable === false) throw new Error(`requested simulator is unavailable: ${udid}`);
  if (device.state === "Booted") return "ready";
  if (device.state === "Shutdown") return "boot";
  throw new Error(`requested simulator has unsupported state ${device.state}: ${udid}`);
}

async function ensureSimulator(udid: string): Promise<void> {
  if (requiredSimulatorAction(await listSimulatorDevices(), udid) === "boot") {
    await capture(["xcrun", "simctl", "boot", udid]);
    await capture(["xcrun", "simctl", "bootstatus", udid, "-b"]);
  }
  if (!requestedDeviceIsBooted(await listSimulatorDevices(), udid)) {
    throw new Error(`requested simulator did not become booted and available: ${udid}`);
  }
}

async function shutdownSimulator(udid: string, run: typeof capture): Promise<void> {
  const devices = parseSimulatorDevices(
    await run(["xcrun", "simctl", "list", "devices", "--json"]),
  );
  if (requiredSimulatorAction(devices, udid) === "ready") {
    await run(["xcrun", "simctl", "shutdown", udid]);
  }
}

export function shouldCopyPath(path: string): boolean {
  return !(
    path === ".env" ||
    path.startsWith("apps/mobile/ios/") ||
    path.startsWith("apps/mobile/android/") ||
    path.includes("/node_modules/") ||
    path.includes("/.expo/")
  );
}

async function createWorkspace(repoRoot: string): Promise<string> {
  const listed = await capture(
    ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
    repoRoot,
  );
  const files = listed.split("\0").filter(Boolean).filter(shouldCopyPath);
  if (files.length === 0) throw new Error("isolated source file corpus is empty");
  const target = await mkdtemp(join(tmpdir(), "divineruin-story-208-"));
  let copied = 0;
  for (const relative of files) {
    const source = join(repoRoot, relative);
    const destination = join(target, relative);
    const metadata = await lstat(source).catch((error: NodeJS.ErrnoException) => {
      if (error.code === "ENOENT") return null;
      throw error;
    });
    if (!metadata) continue;
    await mkdir(dirname(destination), { recursive: true });
    if (metadata.isSymbolicLink()) {
      await symlink(await readlink(source), destination);
      copied += 1;
    } else if (metadata.isFile()) {
      await copyFile(source, destination);
      copied += 1;
    }
  }
  if (copied === 0) {
    await rm(target, { recursive: true, force: true });
    throw new Error("isolated source copy produced no files");
  }
  await capture(["git", "init", "--quiet"], target);
  return target;
}

async function requireNonemptyFile(path: string): Promise<void> {
  const metadata = await stat(path).catch(() => null);
  if (!metadata?.isFile() || metadata.size === 0)
    throw new Error(`required file is missing or empty: ${path}`);
}

async function requireGeneratedNativeProjects(mobileRoot: string): Promise<void> {
  await requireNonemptyFile(join(mobileRoot, "ios/Podfile"));
  await requireNonemptyFile(join(mobileRoot, "android/settings.gradle"));
}

async function reservePort(): Promise<number> {
  const server = createServer();
  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  const address = server.address();
  if (!address || typeof address === "string") throw new Error("failed to reserve a Metro port");
  await new Promise<void>((resolve, reject) =>
    server.close((error) => (error ? reject(error) : resolve())),
  );
  return address.port;
}

function startMetro(
  mobileRoot: string,
  port: number,
  env: Record<string, string | undefined>,
): Promise<OwnedProcess> {
  const child = Bun.spawn(["bun", "expo", "start", "--dev-client", "--port", String(port)], {
    cwd: mobileRoot,
    env: definedEnv({ ...env, CI: "1", ...expoStartEnv }),
    stdout: "inherit",
    stderr: "inherit",
  });
  return Promise.resolve({
    pid: child.pid,
    exited: child.exited,
    kill: (signal) => child.kill(signal),
  });
}

async function waitForMetro(
  process: OwnedProcess,
  port: number,
  signal?: AbortSignal,
): Promise<void> {
  let exit: number | null | undefined;
  void process.exited.then((value) => {
    exit = value;
  });
  const deadline = Date.now() + 120_000;
  while (Date.now() < deadline) {
    signal?.throwIfAborted();
    if (exit !== undefined)
      throw new Error(`Metro exited before readiness with status ${String(exit)}`);
    try {
      const response = await fetch(`http://127.0.0.1:${port}/status`, {
        signal: signal
          ? AbortSignal.any([signal, AbortSignal.timeout(1_000)])
          : AbortSignal.timeout(1_000),
      });
      if (response.ok && (await response.text()).includes("packager-status:running")) return;
    } catch {
      // Connection refusal is expected while the owned Metro process starts.
    }
    await Bun.sleep(500);
  }
  throw new Error(`Metro readiness timed out on port ${port}`);
}

async function stopMetro(process: OwnedProcess): Promise<void> {
  process.kill("SIGTERM");
  const stopped = await Promise.race([
    process.exited.then(() => true),
    Bun.sleep(10_000).then(() => false),
  ]);
  if (!stopped) {
    process.kill("SIGKILL");
    await process.exited;
  }
}

async function removeWorkspace(root: string): Promise<void> {
  await rm(root, { recursive: true, force: true });

  const derivedData = join(homedir(), "Library/Developer/Xcode/DerivedData");
  const entries = await readdir(derivedData, { withFileTypes: true }).catch(
    (error: NodeJS.ErrnoException) => {
      if (error.code === "ENOENT") return [];
      throw error;
    },
  );
  // One unreadable folder must not strand the orphans after it; report every one at the end.
  const failures: unknown[] = [];
  for (const entry of entries) {
    if (!entry.isDirectory() || !entry.name.startsWith("divineruin-")) continue;
    const folder = join(derivedData, entry.name);
    await sweepDerivedDataFolder(folder).catch((error: unknown) => failures.push(error));
  }
  if (failures.length > 0) throw new AggregateError(failures, "DerivedData sweep left folders");
}

async function sweepDerivedDataFolder(folder: string): Promise<void> {
  const workspace = await capture([
    "/usr/bin/plutil",
    "-extract",
    "WorkspacePath",
    "raw",
    "-expect",
    "string",
    "-n",
    "-o",
    "-",
    join(folder, "info.plist"),
  ]);
  if (!isAbsolute(workspace)) throw new Error(`Invalid WorkspacePath in ${folder}`);

  try {
    await stat(workspace);
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
    await rm(folder, { recursive: true, force: true });
  }
}

export function createNativeBuildDeps(repoRoot: string): NativeBuildDeps {
  const ownedDeps = createRealOwnedSimulatorDeps(repoRoot);
  return {
    loadRootEnvironment: async (root) => parseEnv(await readFile(join(root, ".env"), "utf8")),
    requireNonemptyFile,
    resolveOwnedSimulator: (requested) => resolveOwnedSimulator(ownedDeps, requested),
    ensureSimulator,
    shutdownSimulator: (udid) => shutdownSimulator(udid, capture),
    probeBackend: async (url) => {
      await fetch(url, { signal: AbortSignal.timeout(5_000) });
    },
    createWorkspace,
    runCommand,
    requireGeneratedNativeProjects,
    isAppInstalled: async (udid, bundleId) => {
      try {
        await capture(["xcrun", "simctl", "get_app_container", udid, bundleId, "app"]);
        return true;
      } catch {
        return false;
      }
    },
    reservePort,
    startMetro,
    waitForMetro: (process, port) => waitForMetro(process as OwnedProcess, port),
    runAcceptance: (env) => runGate(createRealGateDeps(env, repoRoot)),
    stopMetro: (process) => stopMetro(process as OwnedProcess),
    removeWorkspace,
  };
}

export function createProofNativeBuildDeps(
  root: string,
  scope: OwnedProcesses,
  cloneId: string,
): NativeBuildDeps {
  const captureOwned = async (argv: string[], cwd = root) => {
    const child = scope.spawn(argv, { cwd, capture: true });
    try {
      const [stdout, stderr, exit] = await scope.wait(
        Promise.all([
          new Response(child.stdout).text(),
          new Response(child.stderr).text(),
          child.exited,
        ]),
      );
      if (exit !== 0) throw new Error(`${argv.join(" ")} failed: ${stderr.trim()}`);
      return stdout;
    } finally {
      await scope.stop(child);
    }
  };
  const owned = createRealOwnedSimulatorDeps(root, cloneId, captureOwned);
  return {
    // Simulator cleanup uses the uncancelled capture even when this scope is aborted.
    ...createNativeBuildDeps(root),
    loadRootEnvironment: () => Promise.resolve({}),
    resolveOwnedSimulator: async (requested) => {
      const { name, device } = await lookupOwnedSimulator(owned);
      if (!device?.udid) throw new Error(`Owned iOS simulator ${name} is unavailable`);
      const udid = device.udid;
      if (requested !== undefined && requested.trim() !== udid)
        throw new Error(`IOS_SIMULATOR_UDID must name the owned simulator ${name}`);
      console.log(`Owned iOS simulator: ${name} ${udid}`);
      return udid;
    },
    ensureSimulator: async (udid) => {
      const devices = () =>
        captureOwned(["xcrun", "simctl", "list", "devices", "--json"]).then(parseSimulatorDevices);
      // A simulator booted before BlackHole was available can report the route but capture silence.
      if (requiredSimulatorAction(await devices(), udid) === "ready")
        await captureOwned(["xcrun", "simctl", "shutdown", udid]);
      await captureOwned(["xcrun", "simctl", "boot", udid]);
      await captureOwned(["xcrun", "simctl", "bootstatus", udid, "-b"]);
      if (!requestedDeviceIsBooted(await devices(), udid))
        throw new Error(`Owned simulator did not boot: ${udid}`);
    },
    probeBackend: async (url) => {
      const response = await fetch(`${url}/api/inventory`, {
        signal: AbortSignal.any([scope.signal, AbortSignal.timeout(5000)]),
      });
      if (response.status !== 401)
        throw new Error(`Owned API preflight failed: HTTP ${response.status}`);
    },
    createWorkspace: async () => {
      const target = await mkdtemp(join(tmpdir(), "divineruin-native-"));
      console.log(`Owned native build workspace: ${target}`);
      try {
        await cp(root, target, {
          recursive: true,
          filter: (path) => {
            scope.signal.throwIfAborted();
            const relative = path.slice(root.length + 1);
            return (
              shouldCopyPath(relative) &&
              !relative
                .split("/")
                .some((part) =>
                  [
                    ".git",
                    ".env",
                    ".venv",
                    "node_modules",
                    "test-results",
                    ".expo",
                    ".proof",
                  ].includes(part),
                ) &&
              !["apps/mobile/ios", "apps/mobile/android"].includes(relative)
            );
          },
        });
        // The root package prepare script configures Git hooks during Bun install.
        await captureOwned(["git", "init", "--quiet"], target);
        return target;
      } catch (error) {
        await rm(target, { recursive: true, force: true });
        throw error;
      }
    },
    runCommand: async (argv, cwd, env) => {
      const child = scope.spawn(argv, { cwd, env: definedEnv(env) });
      try {
        return {
          exitCode: await scope.wait(child.exited),
          signal: child.signalCode === null ? undefined : String(child.signalCode),
        };
      } finally {
        await scope.stop(child);
      }
    },
    isAppInstalled: async (udid, bundleId) => {
      await captureOwned(["xcrun", "simctl", "get_app_container", udid, bundleId, "app"]);
      return true;
    },
    startMetro: (cwd, port, env) => {
      console.log(`Owned Metro: http://127.0.0.1:${port}`);
      return Promise.resolve(
        scope.spawn(
          ["bun", "expo", "start", "--dev-client", "--localhost", "--port", String(port)],
          {
            cwd,
            // Expo binds the address its Node process resolves for localhost.
            env: definedEnv({
              ...env,
              CI: "1",
              NODE_OPTIONS: "--dns-result-order=ipv4first",
              ...expoStartEnv,
            }),
          },
        ),
      );
    },
    waitForMetro: (process, port) => waitForMetro(process as OwnedProcess, port, scope.signal),
    stopMetro: (process) => scope.stop(process as ReturnType<OwnedProcesses["spawn"]>),
  };
}
