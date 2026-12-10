Bump: patch

Voice and REST now share the same activity slots. Training respects a slot borrowed by an Artificer’s Portable Lab, and simultaneous companion dispatches can start only one errand.

Release steps: From the deployed repository root, quiesce the existing activity writers with `docker compose -f deploy/compose.yml stop server agent` using the configured deployment environment. Run `bun run scripts/migrate.ts` against the configured production Postgres before starting the updated server and agent. Migration 078 writes the slot claim function and stamps in-flight activities. These commands call no paid providers.
