Bump: patch

The nightly test job runs at normal scheduling priority so concurrent builds are less likely to starve it into timeouts.

Release steps:

- Run `bash scripts/super-test-install.sh` on the Mac Mini from a checkout of the stamped release before the next nightly. Deploy timing is independent. Wait for any active nightly to finish before reinstalling because the installer unloads the existing job. The command updates the local schedule and its runner copies, makes no paid calls, and writes no production data.
