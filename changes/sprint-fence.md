Bump: minor

Rogues can now profit from theft. A Quick Fingers steal marks the item as stolen and names the faction it was taken from, such as Thornwatch for an Ashmark patrol. That mark stays with the item: planting stolen goods and looting them back doesn't clean them. Ordinary merchants refuse stolen goods and point you to a fence. Nella, at Accord Dockside, buys them at half the usual price, and an Aelora rogue gets 60% (Honest Hustle). Each sale of faction-marked goods rolls your Deception against DC 12. If you fail, that faction hears about it and your standing drops by 3. You can still use stolen goods up, such as drinking a stolen potion, but they can't go into crafting.

All ten patrons and the Unbound Path can now be chosen at creation. Character creation still offers the four first-share patrons, and naming any other patron, or the Unbound Path, now works.

Release steps:
- Before the agent starts after deploy, apply migration `scripts/migrations/073_inventory_stolen.sql` to the production database. It writes production, is not paid, and leaves every existing inventory row clean.
- Then reseed content from the deployed release checkout: `SEED_PRODUCTION=1 uv run --frozen --project scripts python scripts/seed_content.py`, against the production database. It writes production, is not paid, and loads Nella, the fence buying profile, the active Aelora clause and the fence pricing.
