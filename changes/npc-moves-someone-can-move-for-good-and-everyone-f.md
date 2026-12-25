Bump: minor

Quests can move an NPC to a new room. Other parties find the NPC there at any hour, and quest markers follow. Relocations survive content releases, rollbacks, and reseeds. Content check refuses live quests that send one NPC to two places. The content plan and seed name moves that end because the incoming catalog no longer supports them.

Release steps require stopping the old services, running `bun run migrate` from the new release checkout to create the relocation table, and running `bun run seed` for the production content. Start the new services after both commands succeed.
