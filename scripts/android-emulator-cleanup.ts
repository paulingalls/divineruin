import { homedir } from "node:os";
import { join } from "node:path";
import { sdkTools } from "./android-emulator";

const [action, clone, subject, root, mode, ...rest] = Bun.argv.slice(2);
const androidHome = process.env.ANDROID_HOME || join(homedir(), "Library/Android/sdk");
const { avdmanager } = sdkTools(androidHome);
const command = ["python3", "-B", join(import.meta.dir, "android-emulator-owner.py")];
if (action === "teardown" && clone && subject && root && (mode === "keep" || mode === "delete")) {
  command.push(action, clone, subject, root, avdmanager, mode);
} else if (action === "sweep" && clone && subject) {
  command.push(
    action,
    clone,
    avdmanager,
    subject,
    ...[root, mode, ...rest].filter((id): id is string => id !== undefined),
  );
} else {
  throw new Error("Expected a checkout teardown or clone sweep");
}
const child = Bun.spawn(command, {
  env: {
    ...process.env,
    ANDROID_HOME: androidHome,
    ANDROID_SDK_ROOT: androidHome,
    ANDROID_AVD_HOME: join(homedir(), ".android/avd"),
    ANDROID_USER_HOME: join(homedir(), ".android"),
  },
  stdin: "ignore",
  stdout: "inherit",
  stderr: "inherit",
});
process.exit(await child.exited);
