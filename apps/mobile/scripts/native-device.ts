export type NativePlatform = "ios" | "android";

export interface NativeDevice {
  readonly platform: NativePlatform;
  readonly id: string;
  boot(): Promise<void>;
  install(app: string): Promise<void>;
  isInstalled(): Promise<boolean>;
  openLink(url: string): Promise<void>;
  stopApp(): Promise<void>;
  shutdown(): Promise<void>;
  connect(ports: number[]): Promise<void>;
  maestroArguments(): Promise<string[]>;
}

export function requireNativePlatform(
  platform: string | undefined,
): asserts platform is NativePlatform {
  if (platform !== "ios" && platform !== "android") {
    throw new Error(`Unsupported native platform: ${platform}`);
  }
}
