Bump: patch

Aethos turns to a new season at dawn every two real weeks, and Thyra's Seasonal Attunement follows it. At deploy, the live world moves from spring to the season shown by the clock. Fate-held rolls keep the bonuses they captured.

Release steps:
- Production deployment already reseeds the clock through `scripts/deploy-up.sh`.
- On a local stack, run `bun run seed` from the repository root before restarting the agent. This writes the local database and makes no paid calls.
