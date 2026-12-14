Bump: minor

The Architect, Choir and Still now keep their own fight state, combatant marks, action kinds and combat facts. The combat engine no longer names any of them. Fights, saves, reloads, round checkpoints and dormant scenes behave as before. A saved fight in the old shape now refuses to load and names the old key. The engine-separation milestone fell from 125 to 70. The 11 family values left in the core are all Architect geometry (reshape, shift wall and the domain terrain), and a later sprint takes them.

Release steps:
- Local stacks: before starting the agent, run migrations `scripts/migrations/095_encounter_state_records.sql` and `scripts/migrations/096_encounter_participant_marks.sql`. Together they rewrite saved fights, round checkpoints and dormant Architect and Still scene receipts. Then reseed both packs. Not paid. No production database exists yet.
