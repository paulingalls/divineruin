Bump: minor

The story's scripted moments are now content, and a whole region can go live while people are playing.

- The opening scene, the wounded rider and the lost scout are written as scenes and events in the game pack instead of engine code. A different game can write its own first minutes. The old modules, and the registry that admitted them, are gone.
- The Hollow ambush in the north fields now happens. It is heard once, when the party arrives at that point in the quest or is already there. A party that flees can start the fight again.
- Finishing the Greyvale quest brings one whisper from the lead player's patron, with its own mood. It replaces the generic one, and a favor whisper due to that player at the same moment does not double it. Favor earned is unchanged.
- In a party, everyone present for an event gets its personal rewards, once per character. A guest who was in the rider's fight holds the fragment and the quest, and does not meet the rider again when they lead. A patron's whisper is spoken only for the lead player.
- Walking back into the market now counts as arriving there, so the rider can also find a player who left and came back.
- The DM is told which voice belongs to each person when the party enters a room.
- A region of five places, six voiced people, two quests, three fights and a scripted scene was applied to a running server, worker and DM with nothing rebuilt or restarted. A session already open stays on its own release, and a new session can play the region.
- Faction arrivals, the ruins ripple and the Millhaven siege are still held back.
- Applying content now reads a running container's version from the container itself, so an image rebuilt under the same tag no longer breaks the preview.

Migrations 125 and 126 add tables for events and scenes. Migration 127 permanently drops the retired `scene_encounters` table. Content snapshots already made keep their own copy until they are retired. Scene progress saved by an older build is not carried over, so an existing local character can meet the lost scout again, and the rider does not come for them.

Release steps:

1. On the production host, export the existing `DEPLOY_ENV_FILE`, `MEDIA_PUBLISH_ENV_FILE`, `COMPOSE_PROJECT_NAME`, and managed Postgres `DATABASE_URL` in the release checkout. `deploy-up.sh` refuses without the media publisher file. Run `docker compose -f deploy/compose.yml stop agent worker world` before taking the backup. This stops production services and has no paid API calls.
2. Run `pg_dump --dbname="$DATABASE_URL" --format=custom --file=pre-scene-registry-drop.dump` and verify the backup with `pg_restore --list pre-scene-registry-drop.dump`. These commands read production and write the local backup. After both succeed, run `bash scripts/deploy-up.sh` from the same checkout. Deployment builds, publishes media, migrates and seeds before starting the new services. It writes production and has no paid API calls. Migration and seeding commit separately. If seeding fails after migration 127, keep the services stopped while fixing forward or restoring the backup.
3. On a local stack, run `bun run migrate` and then `bun run seed` before starting the agent or worker. These commands write the local database and have no paid API calls.

Applying or rolling back to a pre-drop content artifact with current tooling fails with `unbound: scene_encounters.json`. The v0.134.0 seed tool fails on the missing `public.scene_encounters` relation and rolls back. Newly started agent and worker builds immediately preceding the drop fail preflight on `scene_encounters`. The v0.134.0 binaries fail earlier on the newer `regions.json` fields. Running sessions retain access to their pinned snapshots until those snapshots retire. Recover with a corrective release or restore the pre-drop backup and start the saved pre-drop images directly. Running `deploy-up.sh` would apply migration 127 again.

After the merge, on the Mac that runs the nightly tests, run `bash scripts/super-test-install.sh` from a clean, updated develop checkout. It updates the local scheduler and has no paid calls or production writes.
