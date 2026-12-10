Bump: patch

Voice and REST now use the same workspace access rules for crafting, including timed rentals and Portable Labs.

Release steps:
- Before deploying the agent or server, run `bun run migrate` from the release checkout with `DATABASE_URL` set to the production database. This writes the production schema and calls no paid providers.
