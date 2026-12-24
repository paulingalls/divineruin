#!/usr/bin/env bash
set -euo pipefail
: "${DEPLOY_ENV_FILE:?supply an operator env file}"
export DEPLOY_ENV_FILE
: "${MEDIA_PUBLISH_ENV_FILE:?supply a separate media publisher env file}"
[[ -r "$MEDIA_PUBLISH_ENV_FILE" ]] || { echo "Media publisher env file is unreadable" >&2; exit 1; }
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RELEASE_VERSION="$(git -C "$root" describe --tags --always --dirty)"
operator_user="$(id -un)"
operator_host="$(hostname -s)"
CONTENT_APPLIED_BY="$operator_user@$operator_host"
export RELEASE_VERSION CONTENT_APPLIED_BY
compose=(docker compose -f "$root/deploy/compose.yml" "$@")
# Agent, worker and world share a tag. Build it once from agent.
"${compose[@]}" build migrate server agent
"${compose[@]}" run --rm --no-deps -T --pull never --env-from-file "$MEDIA_PUBLISH_ENV_FILE" migrate
# Docker populates the shared media volume while creating the first container.
"${compose[@]}" --parallel 1 up -d --force-recreate --no-build --no-deps server agent worker world
