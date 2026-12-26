import { readdir } from "node:fs/promises";
import { join } from "node:path";
import { requireNativePlatform, type NativePlatform } from "../apps/mobile/scripts/native-device";

// Only this journey needs a BlackHole 2ch device, so it is its own Proof task.
export const microphoneFlow = "native-transport.yaml";
const simulatorGroups = [
  { files: ["launch.yaml"] },
  { files: ["auth-form.yaml"] },
  { files: ["session-gestures.yaml"], rank: 0 },
  { files: ["choir-encounter.yaml"], rank: 1 },
  { files: ["patron-abilities.yaml"], rank: 2 },
  { files: ["iron-resolve-hud.yaml"], rank: 3 },
  { files: ["http-inventory-refresh.yaml", "http-inventory-resume.yaml"], rank: 5 },
  { files: ["live-material-inventory.yaml"], rank: 4 },
  { files: ["media-download.yaml"], rank: 6 },
] as const;

type SimulatorFlow = (typeof simulatorGroups)[number]["files"][number];
const allFlows = [...simulatorGroups.flatMap<SimulatorFlow>(({ files }) => files), microphoneFlow];
export type Flow = (typeof allFlows)[number];
const flowDir = join(import.meta.dir, "../apps/mobile/.maestro");

export async function nativeRoster() {
  const files = (await readdir(flowDir)).filter((name) => name.endsWith(".yaml")).sort();
  if (JSON.stringify(files) !== JSON.stringify([...allFlows].sort()))
    throw new Error(`Native Maestro journey list differs from ${flowDir}: ${files.join(", ")}`);

  const roster = await Promise.all(
    allFlows.map(async (file) => {
      const text = await Bun.file(join(flowDir, file)).text();
      const config = Bun.YAML.parse(text.split(/^---\s*$/m, 1)[0]!) as { tags?: string[] };
      return { file, android: Array.isArray(config.tags) && config.tags.includes("android") };
    }),
  );
  if (roster.some(({ file, android }) => file === microphoneFlow && android))
    throw new Error(`Cannot tag ${microphoneFlow} for Android: no Android task runs it`);
  if (!roster.some(({ android }) => android)) throw new Error("No Maestro flows tagged android");
  for (const { files } of simulatorGroups) {
    const android = roster.filter((entry) => files.some((file) => file === entry.file));
    if (android.some((entry) => entry.android) && android.some((entry) => !entry.android))
      throw new Error(`Inconsistent Android tags for Maestro group: ${files.join(", ")}`);
  }
  return roster;
}

function calendarOrdinal(night: string) {
  const midnight = new Date(`${night}T00:00:00Z`);
  if (
    !/^\d{4}-\d{2}-\d{2}$/.test(night) ||
    !Number.isFinite(midnight.valueOf()) ||
    midnight.toISOString().slice(0, 10) !== night
  )
    throw new Error(`Invalid NATIVE_NIGHT: ${night}`);
  return midnight.valueOf() / 86_400_000 + 719_163;
}

export function nativeSelection(
  roster: Awaited<ReturnType<typeof nativeRoster>>,
  platform: NativePlatform,
  microphone: boolean,
  night: string | undefined,
) {
  if (microphone) {
    const flows = [microphoneFlow];
    return { candidates: flows, supported: flows, selected: flows };
  }
  const candidates =
    platform === "android" ? allFlows : allFlows.filter((file) => file !== microphoneFlow);
  const supported = candidates.filter(
    (file) => platform === "ios" || roster.some((entry) => entry.file === file && entry.android),
  );
  if (night === undefined) return { candidates, supported, selected: supported };
  const day = calendarOrdinal(night);
  const selected = simulatorGroups.flatMap<Flow>((group) => {
    const files = group.files.filter((file) => supported.includes(file));
    const rotates = roster.some(({ file, android }) => android && file === group.files[0]);
    if ("rank" in group && rotates && (day + group.rank) % 2 !== (platform === "ios" ? 0 : 1))
      return [];
    return files;
  });
  return { candidates, supported, selected };
}

export function nativeOptions(args: string[]) {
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

const nativeTasks = {
  "native-maestro": { platform: "ios", microphone: false },
  "native-android": { platform: "android", microphone: false },
  "native-microphone": { platform: "ios", microphone: true },
} as const;

export function nativeTask(platform: NativePlatform, microphone: boolean) {
  for (const [task, options] of Object.entries(nativeTasks)) {
    if (options.platform === platform && options.microphone === microphone) return task;
  }
  throw new Error(`No native task for ${platform} with microphone=${microphone}`);
}

if (import.meta.main) {
  const tasks = Object.fromEntries(
    Object.entries(nativeTasks).map(([task, { platform }]) => [task, platform]),
  );
  console.log(JSON.stringify({ roster: await nativeRoster(), tasks }));
}
