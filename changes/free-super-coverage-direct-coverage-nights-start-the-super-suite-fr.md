Bump: patch

Coverage refresh nights launch the scheduled super suite from Bash, preserving
the same Simulator microphone permission behavior as other nights. Coverage
receipts are reduced after the suite passes.

Release steps: After merge and before the next 00:30 run, the lead runs
`bash scripts/super-test-install.sh` on the scheduler Mac from clean, updated
`develop`, then verifies the installed runner with
`cmp scripts/super-test.sh "$HOME/.xp/super/super-test.sh"`. This updates local
launchd and runner files, is unpaid, and is independent of application deploy.
