import { SQL } from "bun";
import { access, appendFile, cp, mkdir, mkdtemp, readdir } from "node:fs/promises";
import { constants } from "node:fs";
import { homedir } from "node:os";
import { basename, join, resolve } from "node:path";
import {
  withOwnedProcesses,
  type OwnedProcesses,
} from "../apps/mobile/scripts/native-transport-processes";
import { maestroLaunch } from "../apps/mobile/scripts/maestro-launch";
import {
  connectFixture,
  connectLiveKit,
  requireNativePlatform,
  type NativeDevice,
} from "../apps/mobile/scripts/native-device";
import { withDatabaseClone } from "./proof-db-clone";
import { androidEnvironment } from "./android-emulator";
import { resolveOwnedEmulator } from "../apps/mobile/scripts/owned-emulator";
import { runNativeBuild } from "../apps/mobile/scripts/verify-native-build";
import { createProofNativeBuildDeps } from "../apps/mobile/scripts/verify-native-build-runtime";
import { runScenario } from "../apps/mobile/scripts/verify-native-transport";
import { withLoopbackInput } from "../apps/mobile/scripts/native-audio-route";
import { loopbackTransport } from "../apps/mobile/scripts/native-loopback-transport";
import { choirProbeScenario } from "../apps/mobile/scripts/verify-choir-encounter";
import {
  withNativeOwnedBackend,
  withPatronProbe,
} from "../apps/mobile/scripts/verify-patron-abilities";
import { withCharacterFixture } from "../apps/mobile/scripts/iron-resolve-fixture";
import { createInventoryProxy } from "../apps/mobile/scripts/verify-http-inventory";
import { runPreparedLiveMaterial } from "../apps/mobile/scripts/verify-live-material-inventory";
import { runMediaDownloadJourney } from "../apps/mobile/scripts/verify-media-download";
import { exportAndVerifyMedia } from "../apps/mobile/scripts/verify-exported-media";

// Only this journey needs a BlackHole 2ch device, so it is its own Proof task.
const microphoneFlow = "native-transport.yaml";
const simulatorFlows = [
  "launch.yaml",
  "auth-form.yaml",
  "session-gestures.yaml",
  "choir-encounter.yaml",
  "patron-abilities.yaml",
  "iron-resolve-hud.yaml",
  "http-inventory-refresh.yaml",
  "http-inventory-resume.yaml",
  "live-material-inventory.yaml",
  "media-download.yaml",
] as const;

const allFlows = [...simulatorFlows, microphoneFlow] as const;
type Flow = (typeof allFlows)[number];

function nativeOptions(args: string[]) {
  let platform: string | undefined = "ios";
  let microphone = false;
  for (let index = 0; index < args.length; index++) {
    const arg = args[index];
    if (arg === "--platform") platform = args[++index];
    else if (arg === "--microphone") microphone = true;
    else throw new Error(`Unknown native Maestro argument: ${arg}`);
  }
  requireNativePlatform(platform);
  if (platform === "android" && microphone)
    throw new Error("Android does not support --microphone");
  return { platform, microphone };
}

async function androidFlows(flowDir: string): Promise<Flow[]> {
  const selected: Flow[] = [];
  for (const flow of allFlows) {
    const text = await Bun.file(join(flowDir, flow)).text();
    const header = text.split(/^---\s*$/m, 1)[0]!;
    const config = Bun.YAML.parse(header) as { tags?: string[] };
    if (Array.isArray(config.tags) && config.tags.includes("android")) selected.push(flow);
  }
  if (!selected.length) throw new Error("No Maestro flows tagged android");
  return selected;
}

async function resolveMaestro() {
  const fallback = join(homedir(), ".maestro/bin/maestro");
  const executable = Bun.which("maestro") ?? fallback;
  await access(executable, constants.X_OK).catch((cause: unknown) => {
    throw new Error(`Maestro CLI unavailable in PATH or at ${fallback}`, { cause });
  });
  return executable;
}

function providerEnvironment() {
  const source = process.env;
  const names = [
    "PROOF_NATIVE_CLONE",
    "PROOF_NATIVE_ARTIFACTS",
    "DATABASE_URL",
    "REDIS_URL",
    "PROOF_AGENT_PROVIDER",
    "PROOF_ACCEPTANCE_ADMIN",
    "PROOF_ACCEPTANCE_TEMPLATE",
    "PROOF_ACCEPTANCE_REDIS",
    "PROOF_ACCEPTANCE_REDIS_DATABASES",
    "PROOF_LIVEKIT_WS",
    "PROOF_LIVEKIT_MEDIA_PORT",
    "PROOF_LIVEKIT_HTTP",
    "PROOF_LIVEKIT_KEY",
    "PROOF_LIVEKIT_SECRET",
  ] as const;
  const endpoints = Object.fromEntries(
    names.map((name) => {
      const value = source[name]?.trim();
      if (!value) throw new Error(`Native stack provider must supply ${name}`);
      return [name, value];
    }),
  ) as Record<(typeof names)[number], string>;
  for (const url of [endpoints.DATABASE_URL, endpoints.REDIS_URL, endpoints.PROOF_LIVEKIT_WS]) {
    const endpoint = new URL(url);
    if (endpoint.hostname !== "127.0.0.1" || !endpoint.port)
      throw new Error("Native stack provider must supply explicit loopback endpoints");
  }
  return endpoints;
}

async function requirePassingReport(
  scope: OwnedProcesses,
  root: string,
  report: string,
  flow: string,
) {
  const child = scope.spawn(
    [
      "python3",
      "-c",
      `
import sys
from xml.etree import ElementTree
path, name = sys.argv[1:]
root = ElementTree.parse(path).getroot()
suites = [root] if root.tag == "testsuite" else root.findall("./testsuite")
cases = [case for suite in suites for case in suite.findall("./testcase")]
if len(cases) != 1 or cases[0].get("name") != name:
    raise SystemExit(f"{path}: expected one testcase named {name}")
if cases[0].get("status") != "SUCCESS" or any(
    node.tag in ("failure", "error", "skipped") for node in root.iter()
):
    raise SystemExit(f"{path}: expected a passing testcase")
`,
      report,
      basename(flow, ".yaml"),
    ],
    { cwd: root },
  );
  if ((await scope.wait(child.exited)) !== 0)
    throw new Error(`Maestro flow ${flow} has no passing JUnit report: ${report}`);
}

async function runJourneys(
  scope: OwnedProcesses,
  root: string,
  results: string,
  executable: string,
  environment: Record<string, string>,
  proxy: ReturnType<typeof createInventoryProxy>,
  device: NativeDevice,
  status: Map<Flow, "PASS" | "FAIL">,
  flows: readonly Flow[],
  microphone: boolean,
) {
  const launchUrl = environment.MAESTRO_APP_LAUNCH_URL;
  const udid = device.id;
  const databaseUrl = environment.DATABASE_URL;
  if (!launchUrl || !udid || !databaseUrl)
    throw new Error("Prepared native session did not supply launch, simulator and database");
  const commandLog =
    device.platform === "android" ? join(results, "android-commands.log") : undefined;
  const runArgs = (
    args: string[],
    flow: string,
    output: string,
    variables: Record<string, string>,
    artifact: string,
  ) =>
    scope.spawn(
      [
        ...maestroLaunch(executable),
        ...args,
        "test",
        "--format",
        "junit",
        "--output",
        report(artifact),
        `--test-output-dir=${output}`,
        ...Object.entries({ APP_LAUNCH_URL: launchUrl, ...variables }).flatMap(([key, value]) => [
          "-e",
          `${key}=${value}`,
        ]),
        join(root, "apps/mobile/.maestro", flow),
      ],
      { cwd: root, env: environment },
    );
  const report = (flow: string) => join(results, `${flow}.xml`);
  const iosArguments = device.platform === "ios" ? await device.maestroArguments() : [];
  const spawnMaestro = (
    flow: string,
    output: string,
    variables: Record<string, string>,
    artifact = flow,
  ) => runArgs(iosArguments, flow, output, variables, artifact);
  const maestro = async (
    flow: Flow,
    variables: Record<string, string> = {},
    artifact: string = flow,
  ) => {
    const child = commandLog
      ? runArgs(await device.maestroArguments(), flow, join(results, artifact), variables, artifact)
      : spawnMaestro(flow, join(results, artifact), variables, artifact);
    let result: number | null = null;
    try {
      result = await scope.wait(child.exited);
      if (result !== 0) throw new Error(`Maestro failed: ${artifact}`);
    } finally {
      if (commandLog) {
        await scope.stop(child);
        await appendFile(commandLog, `maestro ${flow} ${result === 0 ? "OK" : "FAILED"}\n`);
      }
    }
  };
  const journey = async (flow: Flow, run = () => maestro(flow)) => {
    if (!flows.includes(flow)) return;
    status.set(flow, "FAIL");
    await run();
    await requirePassingReport(scope, root, report(flow), flow);
    status.set(flow, "PASS");
  };
  // Expo relaunch can crash a mounted screen, and XCTest can retain a cleared app's old process.
  const stopAppBeforeDevClientLaunch = () => device.stopApp();
  const prepared = { launchUrl, spawnMaestro, results };
  if (microphone) {
    await journey(microphoneFlow, () =>
      withLoopbackInput(scope, root, udid, (deviceUID) =>
        runScenario(
          scope,
          root,
          environment,
          udid,
          "none",
          loopbackTransport(deviceUID, results),
          prepared,
        ),
      ),
    );
    return;
  }
  await journey("launch.yaml");
  await journey("auth-form.yaml", async () => {
    if (device.platform === "ios") await stopAppBeforeDevClientLaunch();
    await maestro("auth-form.yaml");
  });
  await journey("session-gestures.yaml", async () => {
    const sql = new SQL(databaseUrl);
    try {
      const [row] = await sql<{ code: string }[]>`
        SELECT code FROM auth_codes
        WHERE account_id = (SELECT id FROM accounts WHERE email = 'acceptance@divineruin.test')
          AND used = FALSE AND expires_at > NOW()
        ORDER BY id DESC LIMIT 1`;
      if (!row) throw new Error("Native auth flow did not issue a current code");
      await maestro("session-gestures.yaml", { AUTH_CODE: row.code });
    } finally {
      await sql.close();
    }
  });
  await journey("choir-encounter.yaml", async () => {
    // Maestro's stopApp can miss the app's exit and take its XCTest driver down.
    await stopAppBeforeDevClientLaunch();
    await runScenario(scope, root, environment, udid, "none", choirProbeScenario, prepared);
  });
  if (flows.includes("patron-abilities.yaml") || flows.includes("media-download.yaml"))
    await connectLiveKit(device, environment);
  await journey("patron-abilities.yaml", async () => {
    await withPatronProbe(
      scope,
      root,
      environment,
      join(results, "patron-probe"),
      async (route) => {
        await connectFixture(device, route, "endpoint");
        await maestro("patron-abilities.yaml", { PATRON_ROUTE: route });
      },
    );
  });
  await journey("iron-resolve-hud.yaml", async () => {
    if (device.platform === "android") await stopAppBeforeDevClientLaunch();
    await withCharacterFixture(proxy.origin, databaseUrl, async (route) => {
      await connectFixture(device, route, "fixture");
      await maestro("iron-resolve-hud.yaml", { ROUTE_URL: route });
    });
  });
  if (
    flows.includes("http-inventory-refresh.yaml") ||
    flows.includes("http-inventory-resume.yaml")
  ) {
    await stopAppBeforeDevClientLaunch();
    await proxy.run(scope, databaseUrl, (file, route, after) => {
      if (file !== "http-inventory-refresh.yaml" && file !== "http-inventory-resume.yaml")
        throw new Error(`Unexpected native HTTP inventory flow: ${file}`);
      return journey(file, async () => {
        await maestro(file, { ROUTE_URL: route });
        await after();
      });
    });
  }
  await journey("live-material-inventory.yaml", async () => {
    await stopAppBeforeDevClientLaunch();
    await runPreparedLiveMaterial(scope, results, environment, async (variables) => {
      await connectFixture(device, variables.ROUTE_URL, "fixture");
      await maestro("live-material-inventory.yaml", variables);
    });
  });
  await journey("media-download.yaml", async () => {
    await stopAppBeforeDevClientLaunch();
    await runMediaDownloadJourney(
      scope,
      root,
      results,
      environment,
      proxy,
      device.mediaCache,
      async (route) => {
        await connectFixture(device, route, "endpoint");
        const initial = "media-download-before-restart";
        await maestro(
          "media-download.yaml",
          { MEDIA_ROUTE: route, MEDIA_DONE: "Restart media app" },
          initial,
        );
        await requirePassingReport(scope, root, report(initial), "media-download.yaml");
        // Let XCTest reconnect between launches of the Expo dev client.
        await stopAppBeforeDevClientLaunch();
        await maestro("media-download.yaml", {
          MEDIA_ROUTE: route,
          MEDIA_DONE: "Media journey complete",
        });
      },
    );
  });
}

async function captureAndroid(
  scope: OwnedProcesses,
  cwd: string,
  argv: string[],
  env: Record<string, string | undefined>,
  input?: string,
): Promise<string> {
  const adbTimeout = argv[0]?.endsWith("/adb")
    ? argv[3] === "install"
      ? 120000
      : 10000
    : undefined;
  const child = scope.spawn(argv, { cwd, env, capture: true, input, timeout: adbTimeout });
  try {
    const [out, err, code] = await scope.wait(
      Promise.all([
        new Response(child.stdout).text(),
        new Response(child.stderr).text(),
        child.exited,
      ]),
    );
    if (code !== 0) throw new Error(`${argv[0]} exited ${code}: ${err.trim() || out.trim()}`);
    return out;
  } finally {
    await scope.stop(child);
  }
}

function presentEnvironment(env: Record<string, string | undefined>): Record<string, string> {
  return Object.fromEntries(
    Object.entries(env).filter((entry): entry is [string, string] => entry[1] !== undefined),
  );
}

async function runNativeMaestro() {
  const { platform, microphone } = nativeOptions(Bun.argv.slice(2));
  const task =
    platform === "android" ? "native-android" : microphone ? "native-microphone" : "native-maestro";
  const prefix = platform === "android" ? "native-maestro[android]" : "native-maestro";
  const status = new Map<Flow, "PASS" | "FAIL">();
  const iosFlows: readonly Flow[] = microphone ? [microphoneFlow] : simulatorFlows;
  const candidates: readonly Flow[] = platform === "android" ? allFlows : iosFlows;
  let flows = candidates;
  try {
    const provider = providerEnvironment();
    const executable = await resolveMaestro();
    const root = resolve(import.meta.dir, "..");
    const resultsRoot = join(root, "test-results/native-maestro", task);
    await mkdir(resultsRoot, { recursive: true });
    const results = await mkdtemp(join(resultsRoot, "run-"));
    const baseEnvironment = {
      ...presentEnvironment(process.env),
      ...provider,
      LIVEKIT_URL: provider.PROOF_LIVEKIT_WS,
      LIVEKIT_API_KEY: provider.PROOF_LIVEKIT_KEY,
      LIVEKIT_API_SECRET: provider.PROOF_LIVEKIT_SECRET,
      // CocoaPods needs a UTF-8 locale in Proof and launchd’s minimal environments.
      LC_ALL: "en_US.UTF-8",
      ALLOW_PAID_TESTS: "",
      REQUIRE_REAL_LLM: "",
    };
    const artifacts = join(provider.PROOF_NATIVE_ARTIFACTS, task);
    try {
      const flowDir = join(root, "apps/mobile/.maestro");
      const files = (await readdir(flowDir)).filter((name) => name.endsWith(".yaml")).sort();
      if (JSON.stringify(files) !== JSON.stringify([...allFlows].sort()))
        throw new Error(`Native Maestro journey list differs from ${flowDir}: ${files.join(", ")}`);

      if (platform === "android") flows = await androidFlows(flowDir);
      await withDatabaseClone(
        "PROOF_ACCEPTANCE_TEMPLATE",
        baseEnvironment,
        async (cloneEnvironment) => {
          const environment =
            platform === "android"
              ? presentEnvironment(await androidEnvironment(cloneEnvironment))
              : presentEnvironment(cloneEnvironment);
          await withOwnedProcesses(async (scope) => {
            const deps = createProofNativeBuildDeps(root, scope, provider.PROOF_NATIVE_CLONE);
            if (platform === "android") {
              const checkoutRoot = process.env.PROOF_NATIVE_ROOT;
              const checkout = process.env.WT_CHECKOUT_ID;
              if (!checkoutRoot || !checkout)
                throw new Error("Native provider did not supply the physical checkout");
              deps.resolveDevice = (env, packageName) =>
                resolveOwnedEmulator({
                  root,
                  checkoutRoot,
                  clone: provider.PROOF_NATIVE_CLONE,
                  checkout,
                  results,
                  packageName,
                  env,
                  controller: scope.controller,
                  run: (argv, childEnv, input) =>
                    captureAndroid(scope, root, argv, childEnv, input),
                });
            }
            await withNativeOwnedBackend(scope, root, environment, results, async (backend) => {
              const proxy = createInventoryProxy(backend.EXPO_PUBLIC_API_URL);
              try {
                if (platform === "ios" && !microphone)
                  await exportAndVerifyMedia(scope, root, results, backend);
                console.log(
                  `Native provider: API ${proxy.origin}, Postgres port ${new URL(backend.DATABASE_URL!).port}, ` +
                    `Valkey port ${new URL(provider.REDIS_URL).port}, LiveKit ${provider.PROOF_LIVEKIT_WS}`,
                );
                await runNativeBuild({
                  repoRoot: root,
                  platform,
                  processEnv: {
                    ...backend,
                    EXPO_PUBLIC_API_URL: proxy.origin,
                  },
                  deps,
                  prepared: (env, device) =>
                    runJourneys(
                      scope,
                      root,
                      results,
                      executable,
                      presentEnvironment(env),
                      proxy,
                      device,
                      status,
                      flows,
                      microphone,
                    ),
                });
              } finally {
                await proxy.stop();
              }
            });
          });
        },
      );
      if (status.size !== flows.length || flows.some((flow) => status.get(flow) !== "PASS"))
        throw new Error("Native Maestro finished without a passing report for every selected flow");
    } finally {
      await mkdir(artifacts, { recursive: true });
      await cp(results, artifacts, { recursive: true });
      console.log(`Native Maestro artifacts: ${artifacts}`);
    }
  } finally {
    for (const flow of candidates) {
      const result = flows.includes(flow) ? (status.get(flow) ?? "NOT RUN") : "NOT ON ANDROID";
      console.log(`${prefix}: ${flow} ${result}`);
    }
  }
}

if (import.meta.main) await runNativeMaestro();
