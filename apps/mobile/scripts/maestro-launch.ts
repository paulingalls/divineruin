// Maestro contacts every device on the shared adb server before it applies --device, on iOS
// runs too. It has no flag to stop that, so the launch denies it the server's port.
const NO_SHARED_ADB =
  '(version 1)(allow default)(deny network-outbound (remote tcp "localhost:5037"))';

export function maestroLaunch(executable = "maestro"): string[] {
  return ["/usr/bin/sandbox-exec", "-p", NO_SHARED_ADB, executable];
}
