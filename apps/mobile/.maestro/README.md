# Maestro acceptance flows

The scheduled Proof `super` set runs the native journeys after the other tasks
and their providers finish. `native-microphone` runs `native-transport.yaml`,
the only journey that needs a BlackHole 2ch device. `native-maestro` runs the
ten remaining iOS journeys. `native-android-microphone` runs native transport
on Android. `native-android` runs the ten other flows tagged `android`. Run
the tasks from the repository root.

```sh
bunx proof run --fresh --tasks native-maestro
bunx proof run --fresh --tasks native-microphone
bunx proof run --fresh --tasks native-android
bunx proof run --fresh --tasks native-android-microphone
```

Proof provisions checkout-owned Postgres, Valkey and LiveKit. The iOS tasks use
the clone's `divineruin-native-<clone id>` simulator. Android uses the checkout's
`divineruin-native-<checkout id>` AVD. The runner reverses Metro, the API proxy,
LiveKit signalling and TCP media, and the loopback fixture ports. It removes its
reversals at shutdown. Android requires Apple Silicon, JDK 17 and the Android
SDK command-line tools. The first run provisions the API 36 Google APIs arm64
image. Worktree teardown deletes the checkout's AVD and keeps the primary
checkout's AVD for reuse.

Each task clones the seeded database so its media release changes stay local to
the run. It stops its dev server and removes its temporary sign-in enrollment on
exit. The super log lists journey results. JUnit, device artifacts and Android
command logs are kept under `flake-artifacts/native-maestro-*/<task>/`.

The Mac needs Xcode with an available general iOS runtime, Docker, Maestro on
`PATH` or at `~/.maestro/bin/maestro`, and FFmpeg with AudioToolbox output.
Launchd needs a logged-in GUI session and the clone's owned simulator must
already exist. The manual `verify:native-build` command can provision it from
the target clone. For `native-microphone`, install BlackHole 2ch and grant the
Simulator microphone access. Native transport plays one current-run marker
directly into BlackHole. The task temporarily selects BlackHole as the owned
simulator's input, verifies the route, and restores it on exit. The Mac's
default input and output stay unchanged. The Android microphone task requires
`protoc` and uses the emulator SDK's gRPC service to send the marker to its
owned guest. The probe checks for the current marker on the app's published
audio track on both platforms. The scheduled Choir journey submits
player turns through the probe and checks public tool receipts and native
gameplay delivery. An unavailable prerequisite, an omitted journey, or a
failing flow fails the task.

## Native build cache

Native verification keeps the five most recently used entries per platform
in `~/Library/Caches/divineruin-native/{ios,android}`, shared across checkouts.
Each run prints the cache hit or miss, key and seconds to install. The key
includes the platform's Expo fingerprint and native tool versions. iOS uses
Xcode. Android uses the Gradle JDK, SDK build-tools and NDK versions. Each
scheduled super run gets a new build key. Its iOS tasks share the same entry.

Cached clients load JavaScript and the current API URL from that run's Metro
server. If verification reports an invalid entry, delete the exact key
directory in the error and rerun.

## Journeys

Both platforms run all eleven journeys. The inventory refresh and resume flows share one
proxy and check the app runtime ID across Home. The media journey verifies
the app's cache bytes across a restart through the simulator data container
on iOS and `run-as` on the owned emulator on Android.

| Flow | Behavior |
| --- | --- |
| `launch.yaml` | Development client loads the app and shows the auth entry. |
| `auth-form.yaml` | The mock-email backend accepts the enrolled address and the form advances to code entry. |
| `session-gestures.yaml` | The authenticated session fixture swipes open the HUD, pans the map and swipes the panel away. |
| `native-transport.yaml` | Native LiveKit delivers the loopback microphone marker, received audio and the session-init HUD. |
| `choir-encounter.yaml` | Authenticated probe turns drive public commands and native encounter checkpoints. |
| `patron-abilities.yaml` | The patron HUD renders server state across ability use, rests and disposition changes. |
| `iron-resolve-hud.yaml` | Combat updates add and clear Iron Resolve in the HUD. |
| `http-inventory-refresh.yaml` | Authenticated inventory shows clean and tainted material and pauses polling in the background. |
| `http-inventory-resume.yaml` | The same app and fixture refresh on return and reject a stale held response. |
| `live-material-inventory.yaml` | The inventory panel displays material state captured from a live agent event. |
| `media-download.yaml` | Release soundscapes play from verified device files after a restart, and a newly published loop plays on the same client. |

## Manual smoke checks

```sh
bun run test:e2e:mobile
REQUIRE_EMULATOR=1 REQUIRE_BACKEND=1 bun run test:e2e:mobile
bun run --cwd apps/mobile verify:native-build
```

The manual gate defaults to `launch.yaml` on the already-booted owned iOS
simulator and the running `divineruin-api36` emulator, if present. Start the
Android emulator with `bun run android:emulator`. `REQUIRE_EMULATOR=1` requires
the owned iOS simulator, and `REQUIRE_BACKEND=1` also exercises auth and patron
abilities on iOS. The manual gate can start an API and Metro from the caller's
`DATABASE_URL`. If you supply `MAESTRO_APP_LAUNCH_URL` or use Android, provide
a running backend and enroll the address with
`bun run allow acceptance@divineruin.test`. Use a development-client launch
URL such as `exp+divineruin://expo-development-client/?url=...`.

`verify:native-build` installs the dev client through the same cache, starts Metro, and
runs the manual strict gate using `EXPO_PUBLIC_API_URL` from the caller or the
root `.env`.
