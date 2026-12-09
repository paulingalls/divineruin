Bump: minor

The game's content is now a game pack. Content rows and the audio manifest live in `games/divineruin/content/`, found through one configured path (`GAME_PACK_DIR`, defaulting to that pack), and the JSON Schemas live in a top-level `schema/` folder. Every content kind in the pack now has exactly one schema: archetypes and abilities, companions, spells and gods, items, recipes, pricing, training and errands, creatures, loot tables and both sound catalogs. The Python seeder, the Dungeon Master, the worker and the TypeScript server each validate a row against that one schema where they read it, so a malformed row is refused with its file, row and field instead of failing later in play. The hand-written TypeScript copies of these checks (including the creature validator) are deleted.

Release steps: none.
