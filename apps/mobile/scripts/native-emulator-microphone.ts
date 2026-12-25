import { stimulateMicrophone } from "./native-microphone-stimulus";
import type { NativeTransportDeps } from "./verify-native-transport";

export interface EmulatorMicrophone {
  avd: string;
  serial: string;
  pid: number;
  birth: string;
  port: number;
}

export function emulatorMicrophoneTransport(binding: EmulatorMicrophone, sdk: string) {
  return {
    acousticMarker: true,
    stimulateMicrophone: (scope, root, run) =>
      stimulateMicrophone(scope, root, { ...run, emulator: { ...binding, sdk } }),
  } satisfies Pick<NativeTransportDeps, "acousticMarker" | "stimulateMicrophone">;
}
