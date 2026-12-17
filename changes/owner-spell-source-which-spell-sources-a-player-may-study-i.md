Bump: patch

Spell training uses the same source eligibility in the activity list and when a player starts a study cycle.

Release steps:

- Deploy the Python projection writer first. On the deployment host, from this release checkout with its production environment and managed PostgreSQL `DATABASE_URL`, run `SEED_PRODUCTION=1 bun run seed`. The command uses no paid providers and writes production catalog data and player projections. Activate the REST revision after the reseed succeeds.
- For a combined deployment, use a maintenance window. Pause player traffic and the old writer processes before the release's seed step, then restore traffic after the updated services are active.
