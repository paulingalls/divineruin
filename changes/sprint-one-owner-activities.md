Bump: minor

Starting an activity now follows one rule everywhere. Training, crafting and companion errands each claim their slot through one Postgres function, whether the player asks by voice or through the app. Voice training used to skip the slot check, and voice errands counted without a lock, so two requests at once could both start. Both are fixed. Voice refusals still tell the DM what to say: the player waits for the current activity to finish, and the DM offers to check on it. An Artificer with a Portable Lab can still borrow the training slot for a second craft. Errands are refused for the same reason on both surfaces, by one content-driven gate. A craft takes exactly the time its recipe row lists, and every shipped recipe keeps its current time. The home screen shows the same max HP the game uses, Kaelen's Warrior's Endurance included, because Python now stores it.

Release steps: this list gives the whole order; the four card notes each list part of it. All steps run from the deployed release checkout against production with its `DATABASE_URL` and `REDIS_URL`. None of them calls a paid provider.

1. Before deploy: stop the activity writers and readers with `docker compose -f deploy/compose.yml stop server agent`.
2. Run `bun run scripts/migrate.ts`. Migration 078 adds the slot functions and stamps slots on in-flight activities; 079 adds the errand gate. This writes production.
3. Run `SEED_PRODUCTION=1 bun run seed`. It loads recipe durations and errand templates, refreshes stored max HP, and invalidates cached content. This writes production.
4. Start the updated server and agent.
