Bump: patch

Voice crafting, experimentation, and the crafting menu use the same inventory allocation rules. Crafts leave stolen materials untouched and use eligible tainted materials first.

Release steps: Run `bun run scripts/migrate.ts` in the production deployment environment against the managed PostgreSQL database before the new server and agent take traffic. This applies migration 104, writes the production schema, and makes no paid provider calls.
