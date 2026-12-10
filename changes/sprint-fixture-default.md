Bump: minor

No change to play. Character creation reads its archetype and culture roster from the game's content instead of a list in code. Which archetypes can raise a Veil Ward, and at what level and cost, now comes from each archetype's content row. An archetype without a Ward source now hears "The <archetype> archetype cannot raise a Veil Ward at will." The engine's tests now run on a small fixture game pack instead of Divine Ruin's world: every TypeScript test and most Python families moved over. The remaining Divine Ruin-bound tests are marked and counted by `python3 scripts/shipped_pack_census.py`.

Release steps: all steps run from the deployed release checkout against production with its `DATABASE_URL` and `REDIS_URL`. None calls a paid provider.

1. Before deploy: run `bun run scripts/migrate.ts`. Migration 080 adds the `creation_offer` table. This writes production.
2. Before deploy: run `SEED_PRODUCTION=1 bun run seed` so `creation_offer` and the archetype `veil_ward` rows are seeded. Character creation and Veil Ward refuse loudly until they are. This writes production.
3. Start the updated server and agent after steps 1 and 2 succeed.
