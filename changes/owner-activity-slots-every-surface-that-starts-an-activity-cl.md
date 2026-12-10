Bump: patch

Voice and REST now share the same activity slots. Training respects a slot borrowed by an Artificer’s Portable Lab, and simultaneous companion dispatches can start only one errand.

Release steps: Run `bun run scripts/migrate.ts` from the deployed repository root against the configured production Postgres before starting the updated server and agent. Migration 078 writes the slot claim function and stamps in-flight activities. It calls no paid providers.
