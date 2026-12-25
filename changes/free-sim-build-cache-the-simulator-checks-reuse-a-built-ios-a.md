Bump: patch

Simulator checks reuse the iOS development build across checkouts and load each run's app code and API from its own Metro server. The scheduled checks share one new build per run. Local Postgres startup waits for the TCP listener before migrations begin.

Release steps: After merge and before the next scheduled super run, run `bash scripts/super-test-install.sh` and `cmp scripts/super-test.sh "$HOME/.xp/super/super-test.sh"` from a clean, updated develop checkout on the Mac that runs super. These commands update the local scheduler and require no paid services or production writes.
