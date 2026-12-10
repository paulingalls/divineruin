Bump: patch

Companion errands now give the same refusal reason through voice and REST. Both surfaces use the seeded errand restrictions and the destination's static danger level.

Release steps: From the deployed repository root, run `bun run migrate` followed by `bun run seed` against the configured production database before starting the updated server and agent. Restart both processes so startup validates the new catalog and loads the reseeded templates. These commands call no paid providers.
