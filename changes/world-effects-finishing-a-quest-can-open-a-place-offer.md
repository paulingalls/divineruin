Bump: minor

Finishing a quest can open a place for everyone, change a shared world flag, or offer the party a follow-up quest even when its giver is away. The DM can announce the opening as part of the quest result.

Release steps: Stop the old services. From the new release checkout configured for production, run `bun run migrate` to create the quest offer table, then `bun run seed` to reseed the content. Both commands write to the production database and use no paid providers. Start the new services after both commands succeed.
