Bump: minor

Editing a quest no longer disturbs players who are partway through it. Each player keeps their place, the stages they finished and the rewards they earned. When an edit puts a stage behind someone who has not played it, the author marks it `play` or `skip`: the DM takes the player there next, or leaves it out. In a party, everyone follows their own path, and each phone shows its own player's objective.

A content update now leaves the live world as play left it. NPC state, depleted gathering nodes, merchant shelves and purses all survive. Items removed from a shop's stock list still leave its shelves.

Each seed applies a content release with a version and a hash, and records who applied it and when. `scripts/content_release.py plan <file>` shows what a release would add, change or retire, which players it touches, and what the seed would refuse. It cannot write to the database. Each session summary records the content release and code version it ran on.

A production seed now refuses an edit that removes the stage a player is on, leaves an unplayed stage behind them with no mark, or removes a decision or option they chose, even on a completed quest. Production agents and workers refuse to start on a database with no recorded release.

Release steps:

1. Stop the agent and worker, back up the database, then run `deploy-up.sh`, with the commands below. It applies migrations 108 to 111 and seeds, which records the first release. If v0.125.0 has not been deployed yet, this is the same single deploy: its migration 112 runs with these, and one backup covers both.
2. Release the mobile build only after the agent is deployed. Release it promptly: older builds refuse the new quest update, so their quest panel and objective stay out of date until the player updates. The DM still speaks every quest change.
3. On a local stack, run `bun run migrate` and then `bun run seed` from the repository root before restarting the agent. This writes the local database and makes no paid calls.

On the deployment host, from the release checkout, export the existing `COMPOSE_PROJECT_NAME`, the absolute private `DEPLOY_ENV_FILE`, the matching `DATABASE_URL`, and a new absolute `CONTENT_RELEASE_BACKUP` path. `deploy-up.sh` sets `RELEASE_VERSION` and `CONTENT_APPLIED_BY` itself. These commands write to production and make no paid provider calls.

```sh
set -eu
docker compose -f deploy/compose.yml stop agent worker
for service in agent server; do
  container_id=$(docker compose -f deploy/compose.yml ps -a -q "$service")
  image_id=$(docker inspect --format '{{.Image}}' "$container_id")
  docker image tag "$image_id" "${COMPOSE_PROJECT_NAME}-${service}:pre-content-releases"
done
umask 077
pg_dump --format=custom --file="$CONTENT_RELEASE_BACKUP" --dbname="$DATABASE_URL"
pg_restore --list "$CONTENT_RELEASE_BACKUP" > /dev/null
bash scripts/deploy-up.sh
```

Migration 108 stops the deploy and names the row if a player's active quest points at a stage that does not exist. Nothing is changed in that case.

Migrations 108 and 109 are a one-way boundary. An older agent cannot read the new quest progress or the renamed gods table. To roll back, follow the rollback commands under 0.125.0 in `CHANGELOG.md`, using `$CONTENT_RELEASE_BACKUP` for the backup and `pre-content-releases` for the image tag.
