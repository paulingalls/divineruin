Bump: minor

Four gods' gifts now reach play through the shipped pack's ability registrations
instead of engine code that names them: Zhael's Fate's Thread, Lucky, Foretold
Words and Unravel Fate; Thyra's Seasonal Attunement and Thornwall; Veythar's
Wellspring Echo; and Aelora's Hearthfire. Each behaves as before, with one fix:
a Veythar devotee who casts a prepared reaction with the Wellspring Echo armed
now spends the Echo. Before, the reaction kept it, so it saved Focus and doubled
Resonance on every reaction. A pack whose module claims an ability without the
role it needs now fails at startup and names the module and the id, instead of
failing mid-turn.

Release steps:
- Local stacks, after the merge and before starting the agent or worker: run `bun run migrate` to apply `099_roll_facts.sql` (moves a held attack's Seasons fact under `roll_facts`), `100_structure_contact.sql` (renames saved Thornwall contact markers in live combats and scene snapshots) and `101_ability_combat_records.sql` (moves saved Hearthfire zones into ability-owned combat state), then reseed both packs for the new and renamed `ability_modules` rows (`season` is now `thyra_seasons`). An unmigrated saved combat fails to load and names the old key. Not paid; there is no production database yet.
