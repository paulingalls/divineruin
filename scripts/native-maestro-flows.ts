import { join } from "node:path";
import { requireNativePlatform, type NativePlatform } from "../apps/mobile/scripts/native-device";

// Only this journey needs a BlackHole 2ch device, so it is its own Proof task.
export const microphoneFlow = "native-transport.yaml";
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

export const allFlows = [...simulatorFlows, microphoneFlow] as const;
export type Flow = (typeof allFlows)[number];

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

export async function androidFlows(flowDir: string): Promise<Flow[]> {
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

/** Android reports every journey, so an untagged one shows as NOT ON ANDROID. */
export function journeyGroup(platform: NativePlatform, microphone: boolean): readonly Flow[] {
  if (platform === "android") return allFlows;
  return microphone ? [microphoneFlow] : simulatorFlows;
}

export function nativeTask(platform: NativePlatform, microphone: boolean) {
  if (platform === "android") return "native-android";
  return microphone ? "native-microphone" : "native-maestro";
}
