import { join } from "node:path";
import { AVD_NAME, androidCommand, androidEnvironment, sdkTools } from "./android-emulator";

export function readyEmulator(serial: string | undefined, port: number, devices?: string): boolean {
  return (
    Number.isInteger(port) &&
    port >= 5554 &&
    port <= 5682 &&
    port % 2 === 0 &&
    serial === `emulator-${port}` &&
    (devices === undefined || new RegExp(`^${serial}\\s+device$`, "m").test(devices))
  );
}

export function androidMaestroArguments(port: number): string[] {
  return ["--host", "localhost", "--port", String(port + 1), `--device=localhost:${port + 1}`];
}

export async function findManualEmulator(
  root: string,
  source: Record<string, string | undefined>,
  run = androidCommand,
) {
  const owner = [
    "python3",
    "-B",
    join(root, "scripts/android-emulator-owner.py"),
    "manual",
    AVD_NAME,
  ];
  const { port } = JSON.parse(await run(owner, source)) as { port: number | null };
  if (port === null) return undefined;
  const env = await androidEnvironment(source);
  const adb = sdkTools(env.ANDROID_HOME!).adb;
  const devices = await run([adb, "devices"], env);
  const serial = `emulator-${port}`;
  if (!readyEmulator(serial, port, devices)) return undefined;
  if (env.ANDROID_SERIAL !== undefined && env.ANDROID_SERIAL !== serial)
    throw new Error(`ANDROID_SERIAL must equal the manual emulator ${serial}`);
  if ((JSON.parse(await run(owner, env)) as { port: number | null }).port !== port)
    return undefined;
  return { port, env: { ...env, ANDROID_SERIAL: serial } };
}
