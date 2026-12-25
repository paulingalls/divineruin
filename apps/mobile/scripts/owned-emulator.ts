import { appendFile } from "node:fs/promises";
import { join } from "node:path";
import {
  androidCommand,
  prepareAvd,
  sdkTools,
  setAnimationScales,
  type AndroidEnv,
} from "../../../scripts/android-emulator";
import { androidMaestroArguments, readyEmulator } from "../../../scripts/android-maestro-device";
import { createAndroidMediaCache } from "./native-device-media-cache";
import type { EmulatorMicrophone } from "./native-emulator-microphone";
import type { NativeDevice } from "./native-device";

type RunCommand = (argv: string[], env: AndroidEnv, input?: string) => Promise<string>;
interface EmulatorOptions {
  root: string;
  checkoutRoot: string;
  clone: string;
  checkout: string;
  results: string;
  packageName: string;
  microphone: boolean;
  env: AndroidEnv;
  controller: AbortController;
  run: RunCommand;
}

async function* jsonLines(stream: ReadableStream<Uint8Array>) {
  let pending = "";
  const decoder = new TextDecoder();
  for await (const chunk of stream) {
    pending += decoder.decode(chunk, { stream: true });
    let end: number;
    while ((end = pending.indexOf("\n")) !== -1) {
      const line = pending.slice(0, end);
      pending = pending.slice(end + 1);
      yield JSON.parse(line) as {
        avd?: string;
        port?: number;
        serial?: string;
        ok?: boolean;
        closed?: boolean;
        microphone?: EmulatorMicrophone | null;
      };
    }
  }
  if (pending) throw new Error("Emulator ownership helper returned an incomplete response");
}

export async function resolveOwnedEmulator(opts: EmulatorOptions): Promise<NativeDevice> {
  if (process.arch !== "arm64") throw new Error("Native Android requires an arm64 host");
  const { env, results } = opts;
  const signal = opts.controller.signal;
  const tools = sdkTools(env.ANDROID_HOME!);
  const commandLog = join(results, "android-commands.log");
  const log = (operation: string) => appendFile(commandLog, `${operation}\n`);
  const serverEnv = { ...env };
  delete serverEnv.PROOF_TASK_ID;
  const server = Bun.spawn([tools.adb, "start-server"], {
    env: serverEnv,
    timeout: 15000,
    stdin: "ignore",
    stdout: "ignore",
    stderr: "ignore",
  });
  if ((await server.exited) !== 0) throw new Error("Could not start the shared adb server");
  await log("adb start-server OK");
  signal.throwIfAborted();
  const owner = Bun.spawn(
    [
      "python3",
      "-B",
      join(opts.root, "scripts/android-emulator-owner.py"),
      "run",
      opts.clone,
      opts.checkout,
      opts.checkoutRoot,
      tools.adb,
      tools.emulator,
      join(results, "android-emulator.log"),
    ],
    { env, stdin: "pipe", stdout: "pipe", stderr: "pipe", detached: true },
  );
  const responses = jsonLines(owner.stdout);
  const errors = new Response(owner.stderr).text();
  let closing = false;
  const exit = owner.exited.then(async (code) => {
    if (!closing || code !== 0) {
      const error = new Error(`Emulator ownership helper exited ${code}: ${(await errors).trim()}`);
      opts.controller.abort(error);
      throw error;
    }
  });
  void exit.catch(() => {});
  const read = async () => {
    const next = await responses.next();
    if (next.done) {
      await exit;
      throw new Error("Emulator ownership helper ended without a response");
    }
    return next.value;
  };
  const request = async (operation: string) => {
    await owner.stdin.write(`${operation}\n`);
    await owner.stdin.flush();
    return read();
  };
  const avd = (await read()).avd;
  let serial: string | undefined;
  let port: number | undefined;
  let microphone: EmulatorMicrophone | null | undefined;
  const reversed: number[] = [];
  const assertSerial = () => {
    if (port === undefined || !readyEmulator(serial, port))
      throw new Error(`Refusing Android command for unverified serial ${serial}`);
    if (env.ANDROID_SERIAL !== undefined && env.ANDROID_SERIAL !== serial)
      throw new Error(`ANDROID_SERIAL must equal the owned emulator ${serial}`);
    return serial!;
  };
  const adb = async (args: string[], cleanup = false) => {
    const target = assertSerial();
    if (!cleanup) signal.throwIfAborted();
    if (!(await request("verify")).ok)
      throw new Error(`Ownership verification failed for ${target}`);
    const safeArgs = args[0] === "install" || args[1] === "am" ? args.slice(0, 2) : args;
    const operation = `adb -s ${target} ${safeArgs.join(" ")}`;
    await log(operation);
    try {
      const command = [tools.adb, "-s", target, ...args];
      const output = cleanup
        ? await androidCommand(command, env, undefined, 10000)
        : await opts.run(command, env);
      await log(`${operation} OK${args[1] === "--list" && output ? `\n${output}` : ""}`);
      return output;
    } catch (error) {
      await log(`${operation} FAILED`);
      throw error;
    }
  };
  const shutdown = async () => {
    const failures: unknown[] = [];
    for (const binding of reversed) {
      try {
        await adb(["reverse", "--remove", `tcp:${binding}`], true);
      } catch (error) {
        failures.push(error);
      }
    }
    if (reversed.length) {
      try {
        const after = await adb(["reverse", "--list"], true);
        if (reversed.some((binding) => new RegExp(`(?:^|\\s)tcp:${binding}(?=\\s|$)`).test(after)))
          throw new Error(`Reverse mappings remain on ${serial}`);
      } catch (error) {
        failures.push(error);
      }
    }
    try {
      closing = true;
      if (!(await request("close")).closed) throw new Error("Emulator shutdown not confirmed");
      await owner.stdin.end();
      await exit;
      await log(`Owned emulator ${serial ?? avd} stopped`);
    } catch (error) {
      failures.push(error);
      await owner.stdin.end();
      await exit.catch(() => {});
    }
    if (failures.length) throw new AggregateError(failures, "Android device cleanup failed");
  };
  return {
    platform: "android",
    mediaCache: createAndroidMediaCache((script) =>
      adb(["shell", "run-as", opts.packageName, "sh", "-c", `'${script}'`]),
    ),
    get id() {
      return assertSerial();
    },
    async boot() {
      signal.throwIfAborted();
      if (!avd) throw new Error("Missing owned AVD name");
      await prepareAvd(env, avd, "arm64", opts.run);
      const started = Date.now();
      await log("adb devices for emulator port census");
      ({ port, serial, microphone } = await request(opts.microphone ? "boot-microphone" : "boot"));
      await log("adb devices for emulator port census OK");
      const target = assertSerial();
      const deadline = Date.now() + 240_000;
      while (Date.now() < deadline) {
        signal.throwIfAborted();
        if (
          readyEmulator(target, port!, await opts.run([tools.adb, "devices"], env)) &&
          (await adb(["shell", "getprop", "sys.boot_completed"]).catch(() => "")).trim() === "1"
        ) {
          console.log(
            `Owned Android emulator: ${avd} ${target}, ready in ${(Date.now() - started) / 1000}s`,
          );
          await setAnimationScales((args) => adb(args));
          await adb(["shell", "settings", "put", "global", "hide_error_dialogs", "1"]);
          await adb(["shell", "settings", "put", "secure", "long_press_timeout", "60000"]);
          if (
            (await adb(["shell", "settings", "get", "secure", "long_press_timeout"])).trim() !==
            "60000"
          )
            throw new Error("Android long_press_timeout readback differs from 60000");
          return;
        }
        await Bun.sleep(1000);
      }
      throw new Error(`${avd} did not finish booting on ${target}`);
    },
    async install(app) {
      await adb(["install", "-r", app]);
    },
    async isInstalled() {
      return (await adb(["shell", "pm", "path", opts.packageName])).startsWith("package:");
    },
    async openLink(url) {
      await adb([
        "shell",
        "am",
        "start",
        "-a",
        "android.intent.action.VIEW",
        "-d",
        url,
        opts.packageName,
      ]);
    },
    async stopApp() {
      await adb(["shell", "am", "force-stop", opts.packageName]);
    },
    async prepareVoice(clearData) {
      if (clearData && (await adb(["shell", "pm", "clear", opts.packageName])).trim() !== "Success")
        throw new Error("Could not clear app data on the owned Android emulator");
      await adb(["shell", "pm", "grant", opts.packageName, "android.permission.RECORD_AUDIO"]);
    },
    microphoneBinding() {
      if (!microphone || microphone.serial !== assertSerial())
        throw new Error("No microphone binding for the owned Android emulator");
      return microphone;
    },
    async connect(ports) {
      for (const binding of new Set(ports)) {
        if (!Number.isInteger(binding) || binding <= 0 || binding > 65535)
          throw new Error(`Invalid Android reverse port: ${binding}`);
        if (reversed.includes(binding)) continue;
        // Finish the mutation during cancellation so cleanup sees each completed binding.
        signal.throwIfAborted();
        await adb(["reverse", "--no-rebind", `tcp:${binding}`, `tcp:${binding}`], true);
        reversed.push(binding);
      }
    },
    async maestroArguments() {
      const target = assertSerial();
      if (!(await request("verify")).ok)
        throw new Error(`Ownership verification failed for ${target}`);
      const args = androidMaestroArguments(port!);
      await log(`maestro ${args.join(" ")}`);
      return args;
    },
    shutdown,
  };
}
