Bump: minor

Crafting and training now follow one rule each, whether the player asks by voice or through the app. One Postgres function decides which workspaces a craft can use, including timed rentals and Portable Labs. A Craft Blessing reads the favor tier the game stores and shortens a craft by the same whole seconds on both surfaces; the app can no longer send its own blessing. One Postgres function starts every training cycle, mentor variants included, from the database clock. Every async activity row (crafts, errands, purification, companion idle clips) and every training row is checked against one schema when it is written and when it is read, so a renamed or missing field fails loudly with the row and field instead of reaching the other side silently. A character's favor tier now comes back with the character.

Release steps: this list gives the whole order; the five card notes each list part of it. All steps run from the deployed release checkout against production with its `DATABASE_URL` and `REDIS_URL`. None of them calls a paid provider.

1. Before deploy: stop the activity writers and readers with `docker compose -f deploy/compose.yml stop server agent worker`.
2. Run `bun run scripts/migrate.ts`. Migration 090 adds `accessible_workspaces`, 091 adds `blessed_craft_bounds`, 092 adds `start_training_cycle`. This writes production.
3. Run `SEED_PRODUCTION=1 bun run seed`. The full reseed stamps the stored favor tier on existing pledged characters. This writes production.
4. Start the updated server, agent and worker only after steps 2 and 3 succeed.
5. If a reader rejects an older local training row, delete that row from `training_activities` by the ID in the error; this discards that cycle.
