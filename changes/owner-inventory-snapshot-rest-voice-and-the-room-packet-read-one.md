Bump: patch

The inventory HUD and the Dungeon Master's inventory query now read from the same PostgreSQL snapshot. This keeps stack order, taint and stolen provenance consistent during play.

Release steps: Run `bun run scripts/migrate.ts` in the production deployment environment against the managed PostgreSQL database before the new server and agent take traffic. This applies migration 105, writes the production schema, and makes no paid provider calls.
