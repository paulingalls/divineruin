import { androidMaestroArguments, findManualEmulator } from "./android-maestro-device";
import { maestroLaunch } from "../apps/mobile/scripts/maestro-launch";
import { AVD_NAME } from "./android-emulator";
import { runPatronAbilitiesFlow } from "../apps/mobile/scripts/verify-patron-abilities";
import {
  createRealOwnedSimulatorDeps,
  resolveOwnedSimulator,
  lookupOwnedSimulator,
  OwnedSimulatorProbeError,
  listSimulatorDevices,
  requestedDeviceIsBooted,
} from "../apps/mobile/scripts/owned-simulator";

export interface GateDeps {
  env: Record<string, string | undefined>;
  resolveOwnedSimulator: (requestedUdid?: string) => Promise<string>;
  lookupOwnedSimulator: () => ReturnType<typeof lookupOwnedSimulator>;
  resolveAndroid: () => ReturnType<typeof findManualEmulator>;
  runAndroid: (flows: string[]) => Promise<number | undefined>;
  probeRequestedIos: (udid: string) => Promise<boolean>;
  runMaestro: (device: string, flows: string[]) => Promise<number>;
}

export interface GateResult {
  exitCode: number;
  stdout: string;
  stderr: string;
  maestroInvoked: boolean;
}

const OFFLINE_SAFE_FLOWS = ["launch.yaml"];
const BACKEND_REQUIRED_FLOWS = ["auth-form.yaml", "patron-abilities.yaml"];
function isToolMissing(error: unknown): boolean {
  const message = error instanceof Error ? error.message : String(error);
  return /ENOENT|not found|No such file/i.test(message);
}

function failure(stderr: string): GateResult {
  return { exitCode: 1, stdout: "", stderr, maestroInvoked: false };
}

export async function runGate(deps: GateDeps): Promise<GateResult> {
  const strict = deps.env.REQUIRE_EMULATOR === "1";
  let requestedUdid = deps.env.IOS_SIMULATOR_UDID;
  const flows = [...OFFLINE_SAFE_FLOWS];
  if (deps.env.REQUIRE_BACKEND === "1") flows.push(...BACKEND_REQUIRED_FLOWS);

  if (strict || requestedUdid !== undefined) {
    try {
      requestedUdid = await deps.resolveOwnedSimulator(requestedUdid);
    } catch (error) {
      return failure(error instanceof Error ? error.message : String(error));
    }
  }

  const targets: string[] = [];
  let stdout = "";
  if (requestedUdid) {
    try {
      if (!(await deps.probeRequestedIos(requestedUdid))) {
        return failure(`Requested iOS simulator is not booted and available: ${requestedUdid}`);
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      return failure(`Requested iOS simulator probe failed for ${requestedUdid}: ${message}`);
    }
    targets.push(requestedUdid);
  } else {
    try {
      const { name, device } = await deps.lookupOwnedSimulator();
      if (device?.state === "Booted") targets.push(device.udid!);
      else
        stdout =
          `Maestro acceptance: skipped owned iOS simulator ${name}. ` +
          (device
            ? `Boot it with xcrun simctl boot ${device.udid} && xcrun simctl bootstatus ${device.udid} -b.`
            : "Provision it with bun run --cwd apps/mobile verify:native-build, then boot the owned simulator.");
    } catch (error) {
      if (!(error instanceof OwnedSimulatorProbeError))
        return failure(`Owned iOS simulator lookup failed: ${String(error)}`);
      stdout =
        `Maestro acceptance: skipped owned iOS simulator ${error.simulatorName}. ` +
        "Use bun run --cwd apps/mobile verify:native-build to provision and boot it.";
      if (!isToolMissing(error.cause)) stdout += `\n  - ${error.message}`;
    }
  }

  let exitCode = 0;
  let maestroInvoked = false;
  for (const device of targets) {
    const exit = await deps.runMaestro(device, flows);
    maestroInvoked = true;
    if (exitCode === 0) exitCode = exit;
  }
  if (!requestedUdid) {
    const skip = `Maestro acceptance: skipped Android emulator ${AVD_NAME}. Start it with bun run android:emulator.`;
    try {
      const target = await deps.resolveAndroid();
      const result = target
        ? await deps.runAndroid(flows.filter((flow) => flow !== "patron-abilities.yaml"))
        : undefined;
      if (result === undefined) stdout = [stdout, skip].filter(Boolean).join("\n");
      else {
        maestroInvoked = true;
        if (exitCode === 0) exitCode = result;
      }
    } catch (error) {
      stdout = [stdout, skip, error instanceof Error ? error.message : String(error)]
        .filter(Boolean)
        .join("\n");
      exitCode = exitCode || 1;
    }
  }
  return { exitCode, stdout, stderr: "", maestroInvoked };
}

async function spawnInherit(
  command: string[],
  cwd: string,
  env?: Record<string, string | undefined>,
): Promise<number> {
  const child = Bun.spawn(command, { stdout: "inherit", stderr: "inherit", cwd, env });
  const exit = await child.exited;
  return typeof exit === "number" ? exit : 130;
}

export function maestroCommand(
  deviceArguments: string[],
  flows: string[],
  maestroDir: string,
  appLaunchUrl = "divineruin://",
  ownedAdbPort?: number,
): string[] {
  return [
    ...maestroLaunch(undefined, ownedAdbPort),
    ...deviceArguments,
    "test",
    "-e",
    `APP_LAUNCH_URL=${appLaunchUrl}`,
    ...flows.map((flow) => `${maestroDir}/${flow}`),
  ];
}

export function createRealGateDeps(
  env: Record<string, string | undefined>,
  repoRoot: string,
): GateDeps {
  const mobileDir = `${repoRoot}/apps/mobile`;
  const maestroDir = `${mobileDir}/.maestro`;
  const ownedDeps = createRealOwnedSimulatorDeps(repoRoot);
  return {
    env,
    resolveOwnedSimulator: (requested) => resolveOwnedSimulator(ownedDeps, requested),
    lookupOwnedSimulator: () => lookupOwnedSimulator(ownedDeps),
    resolveAndroid: () => findManualEmulator(repoRoot, env),
    runAndroid: async (flows) => {
      const target = await findManualEmulator(repoRoot, env);
      if (!target) return undefined;
      return spawnInherit(
        maestroCommand(
          androidMaestroArguments(target.port),
          flows,
          maestroDir,
          env.MAESTRO_APP_LAUNCH_URL,
          target.port + 1,
        ),
        mobileDir,
        target.env,
      );
    },
    probeRequestedIos: async (udid) => requestedDeviceIsBooted(await listSimulatorDevices(), udid),
    runMaestro: (udid, flows) =>
      flows.includes("patron-abilities.yaml")
        ? runPatronAbilitiesFlow(repoRoot, udid, env, (launch, scope) =>
            scope.wait(
              scope.spawn(
                maestroCommand(
                  [`--device=${udid}`],
                  flows.filter((f) => f !== "patron-abilities.yaml"),
                  maestroDir,
                  launch,
                ),
                { cwd: mobileDir },
              ).exited,
            ),
          )
        : spawnInherit(
            maestroCommand([`--device=${udid}`], flows, maestroDir, env.MAESTRO_APP_LAUNCH_URL),
            mobileDir,
          ),
  };
}

if (import.meta.main) {
  const repoRoot = new URL("..", import.meta.url).pathname.replace(/\/$/, "");
  const gate = await runGate(createRealGateDeps(process.env, repoRoot));
  if (gate.stdout) console.log(gate.stdout);
  if (gate.stderr) console.error(gate.stderr);
  process.exit(gate.exitCode);
}
