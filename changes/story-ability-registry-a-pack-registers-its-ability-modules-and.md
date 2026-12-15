Bump: minor

Game packs now register both Wild Shape activations. Combat uses those
registrations to check the chosen form, charge resources, and transform the
caster.

Release steps:
- Local stacks: run migration `scripts/migrations/098_ability_modules.sql` and reseed both packs before starting the agent or worker, after the merge. Without the `ability_modules` table and row, startup preflight refuses. Not paid; there is no production database yet.
