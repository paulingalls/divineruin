Bump: minor

Authored scenes and events are now the sole source for the scenes that previously shared an engine registry. Scene cues, combat and catch-up whispers play as before. Migration 127 permanently drops the retired public catalog table. Existing content snapshots retain their old tables until retired.

Release steps:

1. On the production host, export the existing `DEPLOY_ENV_FILE`, `MEDIA_PUBLISH_ENV_FILE`, `COMPOSE_PROJECT_NAME`, and managed Postgres `DATABASE_URL` in the release checkout. `deploy-up.sh` refuses without the media publisher file. Run `docker compose -f deploy/compose.yml stop agent worker world` before taking the backup. This stops production services and has no paid API calls.
2. Run `pg_dump --dbname="$DATABASE_URL" --format=custom --file=pre-scene-registry-drop.dump` and verify the backup with `pg_restore --list pre-scene-registry-drop.dump`. These commands read production and write the local backup. After both succeed, run `bash scripts/deploy-up.sh` from the same checkout. Deployment builds, publishes media, migrates and seeds before starting the new services. It writes production and has no paid API calls. Migration and seeding commit separately. If seeding fails after migration 127, keep the services stopped while fixing forward or restoring the backup.
3. On a local stack, run `bun run migrate` and then `bun run seed` before starting the agent or worker. These commands write the local database and have no paid API calls.

Applying or rolling back to a pre-drop content artifact with current tooling fails with `unbound: scene_encounters.json`. The v0.134.0 seed tool fails on the missing `public.scene_encounters` relation and rolls back. Newly started agent and worker builds immediately preceding the drop fail preflight on `scene_encounters`. The v0.134.0 binaries fail earlier on the newer `regions.json` fields. Running sessions retain access to their pinned snapshots until those snapshots retire. Recover with a corrective release or restore the pre-drop backup and start the saved pre-drop images directly. Running `deploy-up.sh` would apply migration 127 again.
