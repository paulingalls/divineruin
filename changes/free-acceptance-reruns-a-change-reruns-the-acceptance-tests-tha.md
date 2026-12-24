Bump: patch

Local acceptance runs reuse more proofs by selecting measured readers of shared agent code and named schema readers. The nightly run refreshes measurements from successful acceptance tasks, including on a night with test failures.

Release steps: After merge and before the next 00:30 nightly run, run `bash scripts/super-test-install.sh` from clean, updated `develop` on the scheduler Mac. Then run `cmp scripts/super-test.sh "$HOME/.xp/super/super-test.sh"` there. Both commands are unpaid and independent of deploy. They update and verify the local scheduler copy.
