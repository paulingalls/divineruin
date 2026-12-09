Bump: minor

The world now has one content contract. A single command, `content check`, names every broken cross-reference in the content tree: missing locations, NPCs, items, creatures, scenes, voices, ambience and sound files. It runs at every commit, in the release build, and before every seed. Each world kind (regions, locations, NPCs, quests, scenes, encounters, gathering nodes and more) has one JSON Schema that the Python seeder and the TypeScript loaders both validate against. Regions, gathering difficulties, location corruption, starting locations, NPC effect aliases and map positions are content rows rather than code. The game server, the Dungeon Master and the background worker read their content from the database, and no runtime image ships content rows. The agent image now builds for the host's architecture.

Release steps: none.
