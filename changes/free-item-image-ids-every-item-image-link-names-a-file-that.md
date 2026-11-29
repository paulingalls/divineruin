Bump: patch

Inventory and item acquisition cards now show the authored art for 21 items. The Veil Fragment card displays without an image until its art is generated.

Release steps: Run `SEED_PRODUCTION=1 bun run seed` from the release checkout with production database and cache settings before rolling out the release. This writes production catalog data and invalidates cached content. It makes no paid calls.
