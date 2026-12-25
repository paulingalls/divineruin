import type { EmulatorMicrophone } from "./native-emulator-microphone";

export type NativePlatform = "ios" | "android";

export interface NativeMediaCache {
  list(): Promise<string[]>;
  remove(name: string): Promise<void>;
  exists(name: string): Promise<boolean>;
  size(name: string): Promise<number>;
  sha256(name: string): Promise<string>;
}

interface NativeDeviceOperations {
  readonly id: string;
  readonly mediaCache: NativeMediaCache;
  boot(): Promise<void>;
  install(app: string): Promise<void>;
  isInstalled(): Promise<boolean>;
  openLink(url: string): Promise<void>;
  stopApp(): Promise<void>;
  shutdown(): Promise<void>;
  connect(ports: number[]): Promise<void>;
  maestroArguments(): Promise<string[]>;
}

export type NativeDevice = NativeDeviceOperations &
  (
    | { readonly platform: "ios" }
    | {
        readonly platform: "android";
        prepareVoice(clearData: boolean): Promise<void>;
        microphoneBinding(): EmulatorMicrophone;
      }
  );

export function requireNativePlatform(
  platform: string | undefined,
): asserts platform is NativePlatform {
  if (platform !== "ios" && platform !== "android") {
    throw new Error(`Unsupported native platform: ${platform}`);
  }
}

function loopbackPort(endpoint: string | undefined): number {
  if (!endpoint) throw new Error("Native device requires a loopback endpoint");
  const url = new URL(endpoint);
  if (url.hostname !== "127.0.0.1" || !url.port)
    throw new Error("Native device requires an explicit loopback port");
  return Number(url.port);
}

export async function connectLiveKit(device: NativeDevice, environment: Record<string, string>) {
  if (device.platform === "android")
    await device.connect([
      loopbackPort(environment.PROOF_LIVEKIT_WS),
      Number(environment.PROOF_LIVEKIT_MEDIA_PORT),
    ]);
}

export async function connectFixture(device: NativeDevice, route: string | undefined, key: string) {
  if (device.platform !== "android") return;
  const endpoint = route && new URL(route).searchParams.get(key);
  if (!endpoint) throw new Error(`Missing Android fixture route parameter: ${key}`);
  await device.connect([loopbackPort(endpoint)]);
}
