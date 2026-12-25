Bump: minor

The world can hold back, and it can change for good.

- Exits and places can stay shut until the season, the world or the party is ready. The DM says so aloud, and tells anyone who was turned away once when the way opens. Resurrection and resumed sessions are never blocked. Greyvale's ruins still open with either the seal discovery or the veil fragment.
- A quest starts when its giver is present and its time has come, and the DM offers it only then. The three authored Greyvale prerequisites are now enforced. Quests already under way continue as before.
- Finishing a quest can open a place for everyone, set a shared world flag, offer the party a follow-up quest, or move someone to a new place for good. No shipped quest uses these yet. Content check refuses conflicting NPC destinations across the catalog, including retired quests that parties may still finish.
- Boss and scene kits run only in the places they own, and the warm prompt is built in its own module.
- Proof no longer refuses a source that needs more than five covering readers.

Release steps: Stop the old server and agent. From the new release checkout configured for production, run `bun run migrate`, then `bun run seed`. Both write production PostgreSQL and use no paid providers. Start the new server and agent after both succeed. Sessions pinned to an older release are refused rather than resumed, and so is a content rollback to one.
