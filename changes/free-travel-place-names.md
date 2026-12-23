Bump: patch

The voice recognizer now gets pack-authored names for places and characters. If the DM chooses an unavailable travel destination, it gets the reachable names and IDs so it can retry the journey.

Release steps: Standard deployment seeds the target database before the agent restarts. For a local checkout, run `bun run seed` from the repository root before restarting the agent. This writes the local database and makes no paid calls.
