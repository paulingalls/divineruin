Bump: minor

Game packs now register their ability modules, and Wild Shape is the first. Both
Wild Shape activations (the druid ability and the primal spell) reach combat
through that registration. A shaped druid's form now lives in the ability's own
participant state. Selection, resource costs, damage, dismissal and combat end
behave as before. A pack that names an unknown ability module, or two modules
claiming one id, fails at startup and names it. Story land now refuses a new
import of a `test_*` module from the other game pack.

Release steps:
- Local stacks, after the merge and before starting the agent or worker: run `bun run migrate` to apply `097_ability_participant_state.sql` (rewrites saved Wild Shape forms in live combats, round checkpoints and Architect, Still and Choir scene flags) and `098_ability_modules.sql`, then reseed both packs. An unmigrated saved form fails to load and names the old `wild_shape` key. Without the `ability_modules` row, startup preflight refuses. Not paid; there is no production database yet.
