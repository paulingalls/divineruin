Bump: patch

Local reseeds now clear cached game content after saving the new rows, so the next read sees the update immediately. Local reseeds require a reachable Valkey and report a failure if they cannot clear the cache.

Release steps: none.
