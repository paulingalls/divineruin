Bump: minor

The app is now tested on Android as well as iOS.

- Ten of the eleven app journeys run on an Android emulator: launch, sign-in, gestures, the fight with the choir, patron abilities, Iron Resolve, both inventory journeys, live materials and media download. The microphone journey stays on iOS, because sound fed to the Android emulator reached the app in only one run of five.
- Each checkout creates its own Android emulator on first use and removes it with its worktree. Test runs never touch a connected phone or another project's emulator.
- The nightly runs eight journeys four to a platform and swaps them the next night. Launch and sign-in run on both platforms every night, and the microphone journey runs on iOS every night. The log gives each journey's last pass per platform, and the run fails when one is more than 48 hours old.
- The line that says where a sign-in code was sent is easier to read. Inventory quantity badges no longer cover item names, and region names on the map sit clear of their markers.
- Test databases started by the Choir and local test scripts now remove their storage when they finish. Each run used to leave up to 143 MB behind.

Release steps:

1. On the nightly Mac, after merge and before the next 00:30 run, in a clean and updated `develop` checkout: run `bun install --frozen-lockfile`, then `bash scripts/super-test-install.sh`. The installed runner is a copy. The installer refuses by name if an Android tool is missing. It needs the Android SDK and JDK 17, makes no paid calls and writes nothing to production.
2. In production, run the standard `deploy-up.sh` from the release checkout. This release adds no migration. Nothing is deployed today, so the first deploy also needs the 0.132.0 steps.
