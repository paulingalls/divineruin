#!/usr/bin/env bash
set -euo pipefail

preview=false
if [[ "${1:-}" == "--plan" ]]; then
    preview=true
    shift
fi
if [[ $# -lt 1 || "$1" == -* ]]; then
    echo 'usage: content-apply.sh [--plan] <artifact> [compose options]' >&2
    exit 2
fi
if [[ ! -f "$1" || ! -r "$1" ]]; then
    echo "Content release artifact is missing or unreadable: $1" >&2
    exit 1
fi
artifact="$(cd -- "$(dirname -- "$1")" && pwd -P)/$(basename -- "$1")"
shift

: "${DEPLOY_ENV_FILE:?supply an operator env file}"
export DEPLOY_ENV_FILE
publish_env=()
if ! $preview; then
    : "${MEDIA_PUBLISH_ENV_FILE:?supply a separate media publisher env file}"
    [[ -r "$MEDIA_PUBLISH_ENV_FILE" ]] || { echo "Media publisher env file is unreadable" >&2; exit 1; }
    publish_env=(--env-from-file "$MEDIA_PUBLISH_ENV_FILE")
fi
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
compose=(docker compose -f "$root/deploy/compose.yml" "$@")
image="$("${compose[@]}" config --images migrate)"
if ! image_id="$(docker image inspect --format '{{.Id}}' "$image")"; then
    echo "Migrate image $image is unavailable. Run scripts/deploy-up.sh." >&2
    exit 1
fi
version_format='{{range .Config.Env}}{{println .}}{{end}}'
metadata="$(docker image inspect --format "$version_format" "$image_id")"
version="$(sed -n 's/^RELEASE_VERSION=//p' <<< "$metadata")"
if [[ -z "$version" ]]; then
    echo "Migrate image $image has no RELEASE_VERSION. Run scripts/deploy-up.sh." >&2
    exit 1
fi
containers="$("${compose[@]}" ps -q)"
for container in $containers; do
    # A rebuild drops the image a running container came from, so read the container's own environment.
    metadata="$(docker inspect --format "$version_format" "$container")"
    running_version="$(sed -n 's/^RELEASE_VERSION=//p' <<< "$metadata")"
    if [[ -n "$running_version" && "$running_version" != "$version" ]]; then
        echo "Running container $container uses RELEASE_VERSION=$running_version, migrate uses $version." >&2
        exit 1
    fi
done

mount=/app/operator-content-release.json
command=(scripts/.venv/bin/python scripts/content_release.py apply)
if $preview; then
    command=(scripts/.venv/bin/python scripts/content_release.py plan "$mount")
fi
CONTENT_APPLIED_BY="$(id -un)@$(hostname -s)"
export CONTENT_APPLIED_BY

# Remove the build definition so Compose cannot build even if the image disappears after inspection.
exec "${compose[@]}" -f - run --rm --no-deps -T --pull never \
    ${publish_env[@]+"${publish_env[@]}"} --volume "$artifact:$mount:ro" -e "CONTENT_RELEASE=$mount" -e CONTENT_APPLIED_BY \
    migrate "${command[@]}" <<YAML
services:
  migrate:
    build: !reset null
    image: "$image_id"
YAML
