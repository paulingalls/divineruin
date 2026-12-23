Bump: minor

A content release now goes live without a restart. New sessions start on the new content. A session already in progress keeps the release it started with until it ends, even if the player reconnects. The server and the activity worker switch over by themselves, and stay on the last good release if a new one fails to load.

Authors can retire items, spells, recipes, quests, NPCs and places. Players keep what they have: held items still work, known recipes still craft, and quests in progress can be finished for their full reward. Nobody new can get them. Someone standing in a retired place starts their next session in the successor place the author named, and the DM tells them why. The content check requires one live place tagged `starting_area`, so tag a new one before retiring the old.

A retired row can be deleted from the content files only once nobody holds it. `scripts/content_release.py plan` says who still does. The seed refuses an unmarked removal by name; it no longer keeps the row silently.

An operator can put the previous release back with `scripts/content_release.py rollback`. Players keep the items, gold and progress they gained in between. Anything the newer release added is retired, unless other content still needs it; the command lists what it kept and why. The next `deploy-up.sh` applies the checkout's own content again, so bring the checkout in line with the rollback first. The steps are in the [deployment runbook](../docs/ops/production-deployment-architecture.md#roll-back-a-content-release).

Release steps:

1. On a local stack, run `bun run migrate && bun run seed` from the repository root before restarting anything. This writes the local database and makes no paid calls. Every process now refuses to start until a release has been applied this way. If the seed names rows that are missing from the content files, the database still holds content from an old branch: recreate that stack's database, then migrate and seed again.
2. If 0.125.0 or 0.126.0 has yet to be deployed, follow their one-way release steps first, as described under 0.127.0. One backup covers them all.
3. In production, back up the database, then run the standard `deploy-up.sh` from the release checkout. It writes production, makes no paid provider calls, applies migrations 113 and 119, and seeds before starting the services. Older images have not been tested against the migrated database, so an engine rollback restores the backup.
