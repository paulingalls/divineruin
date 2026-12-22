Bump: minor

Aethos now takes 48 real hours to cycle through dawn, morning, afternoon, dusk, and night. The traveling market opens at 06:00 and closes at 20:00 Aethos time, a span of 28 real hours. Existing consignments keep the same number of Aethos days until sale. The traveling cart gets one fresh stock roll, and fixed merchants may carry or reroll weekly stock once as the week index changes.

Release steps:

On the deployment host, from the release checkout, export the existing `COMPOSE_PROJECT_NAME`, the absolute private `DEPLOY_ENV_FILE`, the matching `DATABASE_URL`, and a new absolute `LONG_DAY_BACKUP` path. Use a fail-fast shell. These commands write to production and incur no paid provider calls. Keep the pre-release images and backup through verification.

```sh
set -eu
docker compose -f deploy/compose.yml stop agent worker
for service in agent server; do
  container_id=$(docker compose -f deploy/compose.yml ps -a -q "$service")
  image_id=$(docker inspect --format '{{.Image}}' "$container_id")
  docker image tag "$image_id" "${COMPOSE_PROJECT_NAME}-${service}:pre-long-day"
done
umask 077
pg_dump --format=custom --file="$LONG_DAY_BACKUP" --dbname="$DATABASE_URL"
pg_restore --list "$LONG_DAY_BACKUP" > /dev/null
bash scripts/deploy-up.sh
```

Migration 112 is a one-way boundary for stored data. An older agent reads converted consignments as expired and returns the goods. For rollback, use the same deployment host and exports. Stop the new services, restore the pre-release backup, then start the saved images. Keep the migrate service stopped during rollback and skip `deploy-up.sh`. The schema reset and restore run in one transaction and restore the pre-112 migration ledger along with the data.

```sh
set -eu
docker compose -f deploy/compose.yml stop agent worker server
umask 077
pg_restore --file="$LONG_DAY_BACKUP.sql" "$LONG_DAY_BACKUP"
psql --dbname="$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
  -c 'DROP SCHEMA public CASCADE' -c 'CREATE SCHEMA public' -f "$LONG_DAY_BACKUP.sql"
for service in agent server; do
  docker image tag "${COMPOSE_PROJECT_NAME}-${service}:pre-long-day" "${COMPOSE_PROJECT_NAME}-${service}:latest"
done
docker compose -f deploy/compose.yml up -d --force-recreate --no-build --no-deps server agent worker
for service in server agent worker; do
  saved_service=$service
  if [ "$service" = worker ]; then saved_service=agent; fi
  container_id=$(docker compose -f deploy/compose.yml ps -q "$service")
  running_image=$(docker inspect --format '{{.Image}}' "$container_id")
  saved_image=$(docker image inspect --format '{{.Id}}' "${COMPOSE_PROJECT_NAME}-${saved_service}:pre-long-day")
  test "$running_image" = "$saved_image"
done
```
