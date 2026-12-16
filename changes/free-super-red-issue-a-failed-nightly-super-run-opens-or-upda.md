Bump: patch

Failed nightly super runs open or update a rolling GitHub issue with the tested commit, failure diagnostics and the local log path. The lead closes the issue after identifying the cause.

Release steps: After merge and before the next nightly run, run `bash scripts/super-test-install.sh` from clean, merged `develop` on the scheduled-super Mac. This unpaid step updates the local launch agent and scripts. It writes no production game data.
