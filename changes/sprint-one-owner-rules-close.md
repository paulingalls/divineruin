Bump: minor

REST and voice now share one owner for four rules that used to be written twice: which materials a craft uses up, the inventory a player sees, the companion a player is assigned, and which spell tiers a player can train. A player gets the same answer whether they speak to the Dungeon Master or use the app. `GET /api/content/archetypes` no longer includes `spell_tier_min_levels`, which no client read.

Release steps: run these in order on the deployment host, before the new server, agent and worker take traffic. None of them is paid, and all of them write production.

1. From the repository root, run `bun run scripts/migrate.ts` against the managed PostgreSQL database. This applies migrations 104 and 105.
2. Stop the REST server, the agent workers and the async worker.
3. With the new Python code installed and the production database and Valkey environment loaded, run `SEED_PRODUCTION=1 uv run --frozen --project scripts python scripts/seed_content.py`. This stamps every existing player's assigned companion and unlocked spell tiers.
4. Restart the readers once the reseed succeeds.

The story notes list the same steps for each change. This order covers all of them.
