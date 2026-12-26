import { join } from "node:path";
import { androidPaths, sdkTools } from "./android-emulator";

const [action, clone, subject, root, mode, ...rest] = Bun.argv.slice(2);
const paths = androidPaths(process.env);
const { avdmanager } = sdkTools(paths.ANDROID_HOME);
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
  env: { ...process.env, ...paths },
  stdin: "ignore",
  stdout: "inherit",
  stderr: "inherit",
});
process.exit(await child.exited);
