Bump: minor

The combat engine no longer imports any mentor-variant, Lost Scout, first-episode or Draethar module. Ability variants, the Lost Scout and first-episode scenes, and Draethar's Inner Fire reach the core through registered roles. The scene encounter registry is new, and its rows live in each pack's `scene_encounters.json`. A fixture-pack process loads no Lost Scout or first-episode module. Fights, discoveries, settlements, god whispers and Inner Fire play and report as before, with two exceptions.

Inner Fire is now once per fight across a same-scene reentry. Before, re-entering a dormant scene encounter reset it, so a player could burn it twice in what was the same fight. In a pack that does not register Inner Fire, activating it now refuses before anything is written. Before, it wrote a combat record that the pack could not load.

The engine Measure reads distance 22 (imports 1), down from 33 (imports 12). Proof is v0.39.7.

Release steps:
- Local stacks, after the merge and before starting the agent or worker: run `bun run migrate` to apply `102_scene_encounters.sql` (creates the `scene_encounters` table) and `103_inner_fire_continuation.sql` (moves saved Inner Fire cursors and use lists, in live combats, round checkpoints and scene snapshots, into ability-owned combat state). Then reseed both packs for the new `scene_encounters` rows and the `draethar_inner_fire` `ability_modules` row. An unmigrated saved combat fails to load and names migration 103. A stack that applied an earlier draft of 103 needs the local reset/migrate/seed flow. Not paid; there is no production database yet.
