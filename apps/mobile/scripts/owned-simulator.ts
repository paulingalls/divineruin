import { maestroLaunch } from "./maestro-launch";
import { createSimulatorMediaCache } from "./native-device-media-cache";
import type { NativeDevice } from "./native-device";

export interface OwnedSimulatorDeps {
  cloneId: () => Promise<string>;
  run: (command: string[]) => Promise<string>;
}

interface Runtime {
  identifier?: string;
  version?: string;
  isAvailable?: boolean;
  supportedDeviceTypes?: { identifier?: string; productFamily?: string; name?: string }[];
}
interface Device {
  udid?: string;
  deviceTypeIdentifier?: string;
  name?: string;
  state?: string;
  isAvailable?: boolean;
}

function parseRuntimes(raw: string): Runtime[] {
  const payload = JSON.parse(raw) as { runtimes?: Runtime[] };
  if (!Array.isArray(payload.runtimes) || payload.runtimes.length === 0)
    throw new Error("simctl returned no runtimes");
  return payload.runtimes;
}

function parseDevices(raw: string): Device[] {
  const payload = JSON.parse(raw) as { devices?: Record<string, Device[]> };
  if (
    !payload.devices ||
    typeof payload.devices !== "object" ||
    Array.isArray(payload.devices) ||
    Object.values(payload.devices).some((bucket) => !Array.isArray(bucket))
  )
    throw new Error("simctl returned no devices");
  return Object.values(payload.devices).flat();
}

function versionParts(version: string): number[] {
  if (!/^\d+(?:\.\d+)*$/.test(version)) throw new Error(`invalid iOS runtime version ${version}`);
  return version.split(".").map(Number);
}

function newer(a: Runtime, b: Runtime): number {
  const left = versionParts(a.version ?? "");
  const right = versionParts(b.version ?? "");
  for (let i = 0; i < Math.max(left.length, right.length); i++) {
    const difference = (right[i] ?? 0) - (left[i] ?? 0);
    if (difference) return difference;
  }
  return 0;
}

function ownedDevice(devices: Device[], name: string): Device | undefined {
  const matches = devices.filter((device) => device.name === name);
  if (matches.length > 1) throw new Error(`multiple owned simulators named ${name}`);
  const device = matches.at(0);
  if (
    device &&
    (!device.udid?.trim() ||
      device.isAvailable !== true ||
      !["Booted", "Shutdown"].includes(device.state ?? ""))
  )
    throw new Error(
      `owned simulator ${name} is unusable (state ${device.state}, available ${device.isAvailable}); ` +
        `delete it with \`xcrun simctl delete ${device.udid}\` and rerun`,
    );
  return device;
}

async function ownedName(deps: OwnedSimulatorDeps): Promise<string> {
  const cloneId = (await deps.cloneId()).trim();
  if (!cloneId) throw new Error("clone ID is empty");
  return `divineruin-native-${cloneId}`;
}

export class OwnedSimulatorProbeError extends Error {
  constructor(
    readonly simulatorName: string,
    cause: unknown,
  ) {
    super(`xcrun simctl probe failed: ${cause instanceof Error ? cause.message : String(cause)}`, {
      cause,
    });
  }
}

export async function lookupOwnedSimulator(
  deps: OwnedSimulatorDeps,
): Promise<{ name: string; device?: Device }> {
  const name = await ownedName(deps);
  let raw: string;
  try {
    raw = await deps.run(["xcrun", "simctl", "list", "devices", "--json"]);
  } catch (error) {
    throw new OwnedSimulatorProbeError(name, error);
  }
  const devices = parseDevices(raw);
  return { name, device: ownedDevice(devices, name) };
}

export async function resolveOwnedSimulator(
  deps: OwnedSimulatorDeps,
  requestedUdid?: string,
): Promise<string> {
  const name = await ownedName(deps);
  const runtimes = parseRuntimes(await deps.run(["xcrun", "simctl", "list", "runtimes", "--json"]));
  // A device-specific runtime (e.g. iOS-27-2-iPhone19-4) supports only its one device, the
  // foldable iPhone Duo, which has no Home button for Maestro's pressKey Home.
  const ios = runtimes.filter(
    (runtime) =>
      runtime.isAvailable === true &&
      /^com\.apple\.CoreSimulator\.SimRuntime\.iOS-\d+(?:-\d+)*$/.test(runtime.identifier ?? ""),
  );
  ios.sort(newer);
  const runtime = ios.at(0);
  if (!runtime) throw new Error("no available iOS runtime");
  const devices = parseDevices(await deps.run(["xcrun", "simctl", "list", "devices", "--json"]));
  let device = ownedDevice(devices, name);
  if (requestedUdid !== undefined && requestedUdid.trim() !== device?.udid)
    throw new Error(`IOS_SIMULATOR_UDID must name the owned simulator ${name}`);
  const supported = new Set(runtime.supportedDeviceTypes?.map((type) => type.identifier));
  if (device && !supported.has(device.deviceTypeIdentifier)) {
    if (device.state === "Booted") await deps.run(["xcrun", "simctl", "shutdown", device.udid!]);
    await deps.run(["xcrun", "simctl", "delete", device.udid!]);
    device = undefined;
  }
  if (!device) {
    const phone = runtime.supportedDeviceTypes?.find(
      (type) => type.productFamily === "iPhone" && type.identifier,
    );
    if (!phone?.identifier || !runtime.identifier)
      throw new Error(`iOS runtime ${runtime.version} has no supported iPhone`);
    const udid = (
      await deps.run(["xcrun", "simctl", "create", name, phone.identifier, runtime.identifier])
    ).trim();
    if (!udid) throw new Error("simctl create returned an empty UDID");
    const created = parseDevices(await deps.run(["xcrun", "simctl", "list", "devices", "--json"]));
    device = ownedDevice(created, name);
    if (device?.udid !== udid)
      throw new Error(`created UDID ${udid} does not belong to owned simulator ${name}`);
  }
  return device.udid!;
}

async function capture(command: string[], cwd: string): Promise<string> {
  const child = Bun.spawn(command, { cwd, stdout: "pipe", stderr: "pipe" });
  const [stdout, stderr, exit] = await Promise.all([
    new Response(child.stdout).text(),
    new Response(child.stderr).text(),
    child.exited,
  ]);
  if (exit !== 0) throw new Error(`${command.join(" ")} failed: ${stderr.trim()}`);
  return stdout;
}

export function createRealOwnedSimulatorDeps(
  repoRoot: string,
  cloneId?: string,
  run = (command: string[]) => capture(command, repoRoot),
): OwnedSimulatorDeps {
  return {
    cloneId: () =>
      cloneId !== undefined
        ? Promise.resolve(cloneId)
        : run([
            "bash",
            "-c",
            "source scripts/worktree-common.sh && wt_identity && printf '%s' \"$WT_CLONE_ID\"",
          ]),
    run,
  };
}

export interface SimulatorDevice {
  udid?: string;
  name?: string;
  state?: string;
  isAvailable?: boolean;
}

export function parseSimulatorDevices(raw: string): SimulatorDevice[] {
  const payload = JSON.parse(raw) as { devices?: Record<string, SimulatorDevice[]> };
  const devices = Object.values(payload.devices ?? {}).flat();
  if (devices.length === 0) throw new Error("simctl returned no simulator devices");
  return devices;
}

export function requestedDeviceIsBooted(devices: SimulatorDevice[], udid: string): boolean {
  return devices.some(
    (device) => device.udid === udid && device.state === "Booted" && device.isAvailable !== false,
  );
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

export async function listSimulatorDevices(): Promise<SimulatorDevice[]> {
  return parseSimulatorDevices(
    await capture(["xcrun", "simctl", "list", "devices", "--json"], process.cwd()),
  );
}

export function createSimulatorDevice(
  udid: string,
  bundle: string,
  run: (command: string[]) => Promise<string>,
  cleanup: (command: string[]) => Promise<string>,
  cleanBoot: boolean,
): NativeDevice {
  const command = (action: string, ...args: string[]) => ["xcrun", "simctl", action, udid, ...args];
  const devices = (execute: typeof run) =>
    execute(["xcrun", "simctl", "list", "devices", "--json"]).then(parseSimulatorDevices);
  return {
    platform: "ios",
    id: udid,
    mediaCache: createSimulatorMediaCache(() => run(command("get_app_container", bundle, "data"))),
    async boot() {
      const action = requiredSimulatorAction(await devices(run), udid);
      if (cleanBoot && action === "ready") await run(command("shutdown"));
      if (cleanBoot || action === "boot") {
        await run(command("boot"));
        await run(command("bootstatus", "-b"));
      }
      if (!requestedDeviceIsBooted(await devices(run), udid))
        throw new Error(`Owned simulator did not boot: ${udid}`);
    },
    async install(app) {
      await run(command("install", app));
    },
    async isInstalled() {
      await run(command("get_app_container", bundle, "app"));
      return true;
    },
    async openLink(url) {
      await run(command("openurl", url));
    },
    async stopApp() {
      await run(command("terminate", bundle));
    },
    async shutdown() {
      if (requiredSimulatorAction(await devices(cleanup), udid) === "ready")
        await cleanup(command("shutdown"));
    },
    connect: () => Promise.resolve(),
    maestroCommand: (executable) =>
      Promise.resolve([...maestroLaunch(executable), `--device=${udid}`]),
  };
}
