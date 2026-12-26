// Even iOS Maestro discovery queries the shared adb server and then scans local emulator ports.
// When the server connection is denied, Maestro tries to start adb itself.
const FIRST_EMULATOR_ADB_PORT = 5555;
const LAST_EMULATOR_ADB_PORT = 5683;
const NO_SHARED_ADB = [
  "(version 1)(allow default)",
  '(deny process-exec (regex #"/adb$"))',
  '(deny network-outbound (remote tcp "localhost:5037"))',
  ...Array.from(
    { length: LAST_EMULATOR_ADB_PORT - FIRST_EMULATOR_ADB_PORT + 1 },
    (_, index) =>
      `(deny network-outbound (remote tcp "localhost:${FIRST_EMULATOR_ADB_PORT + index}"))`,
  ),
].join("");

export function maestroLaunch(executable = "maestro", ownedAdbPort?: number): string[] {
  let profile = NO_SHARED_ADB;
  if (ownedAdbPort !== undefined) {
    if (
      !Number.isInteger(ownedAdbPort) ||
      ownedAdbPort < FIRST_EMULATOR_ADB_PORT ||
      ownedAdbPort > LAST_EMULATOR_ADB_PORT ||
      ownedAdbPort % 2 !== 1
    )
      throw new Error(`Invalid owned emulator adb port: ${ownedAdbPort}`);
    profile += `(allow network-outbound (remote tcp "localhost:${ownedAdbPort}"))`;
  }
  return ["/usr/bin/sandbox-exec", "-p", profile, executable];
}
