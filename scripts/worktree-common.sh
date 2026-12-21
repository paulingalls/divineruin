#!/usr/bin/env bash

wt_die() { echo "worktree ownership: $*" >&2; return 1; }

wt_load_docker_helper() {
  local helper
  helper="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/worktree-docker.sh"
  [ -r "$helper" ] || { wt_die "$helper is missing or unreadable; refusing Docker access."; return 1; }
  # shellcheck source=scripts/worktree-docker.sh
  source "$helper"
}

if ! wt_load_docker_helper; then return 1 2>/dev/null || exit 1; fi

wt_hash() {
  if command -v shasum >/dev/null 2>&1; then
    printf '%s' "$1" | shasum -a 256 | awk '{print substr($1,1,12)}'
  else
    printf '%s' "$1" | sha256sum | awk '{print substr($1,1,12)}'
  fi
}

wt_realpath() { python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$1"; }

wt_identity() {
  local root git_dir common_dir
  root="$(git rev-parse --show-toplevel 2>/dev/null)" || return 1
  git_dir="$(git rev-parse --absolute-git-dir 2>/dev/null)" || return 1
  common_dir="$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" || return 1
  WT_ROOT="$(wt_realpath "$root")" || return 1
  WT_GIT_DIR="$(wt_realpath "$git_dir")" || return 1
  WT_COMMON_DIR="$(wt_realpath "$common_dir")" || return 1
  if ! { [ -d "$WT_GIT_DIR" ] && [ -d "$WT_COMMON_DIR" ]; }; then
    wt_die "Git checkout metadata is unreadable; refusing Docker access."
    return 1
  fi
  WT_CLONE_ID="$(wt_hash "$WT_COMMON_DIR")"
  WT_CHECKOUT_ID="$(wt_hash "$WT_GIT_DIR")"
  export WT_ROOT WT_GIT_DIR WT_COMMON_DIR WT_CLONE_ID WT_CHECKOUT_ID
}

wt_is_primary() {
  wt_identity >/dev/null 2>&1 || return 1
  [ "$WT_GIT_DIR" = "$WT_COMMON_DIR" ]
}

wt_offset_for_name() {
  local sum
  sum="$(printf '%s' "$1" | cksum | awk '{print $1}')"
  echo $(( (sum % 900 + 1) * 10 ))
}

wt_sanitize_name() {
  printf '%s' "$1" | tr '[:upper:]' '[:lower:]' \
    | sed -E 's/[^a-z0-9_-]/-/g; s/^[^a-z0-9]+//'
}

wt_project_name() { printf 'dr-%s' "$(wt_sanitize_name "$1")"; }

wt_select_offset() {
  local derived="$1" file="$WT_ROOT/.env" selected source
  if [ "${WT_PORT_OFFSET+x}" = x ]; then
    selected="$WT_PORT_OFFSET"; source="exported WT_PORT_OFFSET"
  elif selected="$(wt_env_value WT_PORT_OFFSET "$file" 2>/dev/null)"; then
    source="$file WT_PORT_OFFSET"
  else
    selected="$derived"; source="checkout identity"
  fi
  case "$selected" in
    ''|*[!0-9]*) wt_die "$source value '${selected:-<empty>}' is invalid; use 0 or a multiple of 10 through 9000."; return 1 ;;
  esac
  if [ "${#selected}" -gt 4 ]; then
    wt_die "$source value $selected is invalid; use 0 or a multiple of 10 through 9000."
    return 1
  fi
  selected=$((10#$selected))
  if [ "$selected" -gt 9000 ] || [ $((selected % 10)) -ne 0 ]; then
    wt_die "$source value $selected is invalid; use 0 or a multiple of 10 through 9000."
    return 1
  fi
  if [ "$WT_GIT_DIR" != "$WT_COMMON_DIR" ] && [ "$selected" -eq 0 ]; then
    wt_die "$source value 0 would target the primary ports from linked checkout $WT_CHECKOUT_ID; use a multiple of 10 from 10 through 9000."
    return 1
  fi
  printf '%s\n' "$selected"
}

wt_derive_ports() {
  local offset="$1" slot
  POSTGRES_HOST_PORT=$((55432 + offset))
  VALKEY_HOST_PORT=$((56379 + offset))
  if [ "$offset" -eq 0 ]; then
    E2E_API_PORT=3001 E2E_APP_PORT=8082 E2E_WEB_PORT=8085 E2E_LH_DEBUG_PORT=9222
    LIVEKIT_ACCEPTANCE_UDP_PORT=7882
    TYPEGEN_PORT_MIN=8890 TYPEGEN_PORT_MAX=8899
    LIVEKIT_ACCEPTANCE_CONTAINER=divineruin-livekit-acceptance
  else
    slot=$((offset / 10 - 1))
    E2E_API_PORT=$((10000 + 5 * slot))
    E2E_APP_PORT=$((E2E_API_PORT + 1))
    E2E_WEB_PORT=$((E2E_API_PORT + 2))
    E2E_LH_DEBUG_PORT=$((E2E_API_PORT + 3))
    LIVEKIT_ACCEPTANCE_UDP_PORT=$((E2E_API_PORT + 4))
    TYPEGEN_PORT_MIN=$((15000 + 10 * slot))
    TYPEGEN_PORT_MAX=$((TYPEGEN_PORT_MIN + 9))
    LIVEKIT_ACCEPTANCE_CONTAINER="dr-livekit-acc-${WT_CLONE_ID}-${WT_CHECKOUT_ID}"
  fi
  export POSTGRES_HOST_PORT VALKEY_HOST_PORT E2E_API_PORT E2E_APP_PORT E2E_WEB_PORT E2E_LH_DEBUG_PORT
  export LIVEKIT_ACCEPTANCE_UDP_PORT LIVEKIT_ACCEPTANCE_CONTAINER TYPEGEN_PORT_MIN TYPEGEN_PORT_MAX
}

wt_expected_env() {
  wt_identity || { wt_die "cannot identify this Git checkout."; return 1; }
  local name key offset
  name="$(basename "$WT_ROOT")"
  if [ "$WT_GIT_DIR" = "$WT_COMMON_DIR" ]; then
    offset=0
    COMPOSE_PROJECT_NAME="$(wt_project_name "$name")"
  else
    key="$WT_CLONE_ID:$name"
    offset="$(wt_offset_for_name "$key")"
    COMPOSE_PROJECT_NAME="$(wt_project_name "$name")-${WT_CLONE_ID:0:8}"
  fi
  WT_OFFSET="$(wt_select_offset "$offset")" || return 1
  offset="$WT_OFFSET"
  wt_derive_ports "$offset"
  DATABASE_URL="postgresql://divineruin:divineruin_dev@127.0.0.1:${POSTGRES_HOST_PORT}/divineruin"
  REDIS_URL="redis://127.0.0.1:${VALKEY_HOST_PORT}"
  export WT_OFFSET POSTGRES_HOST_PORT VALKEY_HOST_PORT COMPOSE_PROJECT_NAME DATABASE_URL REDIS_URL
}

wt_resolved_offset() { wt_expected_env >/dev/null || return 1; printf '%s\n' "$WT_OFFSET"; }

wt_export_env() {
  wt_expected_env
  export DR_CLONE_ID="$WT_CLONE_ID" DR_CHECKOUT_ID="$WT_CHECKOUT_ID"
}

wt_env_value() {
  local key="$1" file="${2:-$WT_ROOT/.env}" line matches value
  [ -r "$file" ] || return 1
  # grep's own status, not a pipeline's: an absent key must return 1.
  matches="$(grep -E "^${key}=" "$file")" || return 1
  line="${matches##*$'\n'}"
  value="${line#*=}"
  case "$value" in
    \"*\") value="${value#\"}"; value="${value%\"}" ;;
    \'*\') value="${value#\'}"; value="${value%\'}" ;;
  esac
  printf '%s' "$value"
}

wt_url_endpoint() {
  python3 -c 'from urllib.parse import urlparse; import sys; u=urlparse(sys.argv[1]); print("{}\t{}\t{}".format(u.scheme,u.hostname or "",u.port or sys.argv[2]))' "$1" "$2"
}

wt_validate_runtime_values() {
  local db_url="${1:-}" redis_url="${2:-}" endpoint
  if [ -n "$db_url" ]; then
    endpoint="$(wt_url_endpoint "$db_url" 5432 2>/dev/null || true)"
    if [ "$endpoint" != $'postgresql\t127.0.0.1\t'"$POSTGRES_HOST_PORT" ]; then
      wt_die "runtime DATABASE_URL conflicts with checkout $WT_CHECKOUT_ID; expected endpoint postgresql://127.0.0.1:$POSTGRES_HOST_PORT. Preserve credentials, path and data when correcting the caller environment, then retry."
      return 1
    fi
  fi
  if [ -n "$redis_url" ]; then
    endpoint="$(wt_url_endpoint "$redis_url" 6379 2>/dev/null || true)"
    if [ "$endpoint" != $'redis\t127.0.0.1\t'"$VALKEY_HOST_PORT" ]; then
      wt_die "runtime REDIS_URL conflicts with checkout $WT_CHECKOUT_ID; expected endpoint redis://127.0.0.1:$VALKEY_HOST_PORT. Preserve credentials, path and data when correcting the caller environment, then retry."
      return 1
    fi
  fi
}

wt_authorize_runtime() {
  local db_url="${1:-}" redis_url="${2:-}"
  wt_validate_settings || return 1
  wt_validate_runtime_values "$db_url" "$redis_url"
}

wt_validate_settings() {
  wt_expected_env || return 1
  local file="$WT_ROOT/.env" key actual expected db_url redis_url db_endpoint redis_endpoint
  [ -r "$file" ] || { wt_die "$file is missing or unreadable. Run bash scripts/init-worktree.sh to create checkout-owned settings."; return 1; }
  for key in COMPOSE_PROJECT_NAME; do
    actual="$(wt_env_value "$key" "$file" 2>/dev/null || true)"
    expected="${!key}"
    if [ "$actual" != "$expected" ]; then
      wt_die "$key=${actual:-<missing>} conflicts with checkout $WT_CHECKOUT_ID (expected $expected). Preserve the data, correct $file, then retry."
      return 1
    fi
  done
  db_url="$(wt_env_value DATABASE_URL "$file" 2>/dev/null || true)"
  redis_url="$(wt_env_value REDIS_URL "$file" 2>/dev/null || true)"
  db_endpoint="$(wt_url_endpoint "$db_url" 5432 2>/dev/null || true)"
  redis_endpoint="$(wt_url_endpoint "$redis_url" 6379 2>/dev/null || true)"
  if [ "$db_endpoint" != $'postgresql\t127.0.0.1\t'"$POSTGRES_HOST_PORT" ]; then
    wt_die "DATABASE_URL conflicts with checkout $WT_CHECKOUT_ID; expected endpoint postgresql://127.0.0.1:$POSTGRES_HOST_PORT. Preserve credentials, path and data when correcting $file, then retry."
    return 1
  fi
  if [ "$redis_endpoint" != $'redis\t127.0.0.1\t'"$VALKEY_HOST_PORT" ]; then
    wt_die "REDIS_URL conflicts with checkout $WT_CHECKOUT_ID; expected endpoint redis://127.0.0.1:$VALKEY_HOST_PORT. Preserve credentials, path and data when correcting $file, then retry."
    return 1
  fi
  for key in POSTGRES_HOST_PORT VALKEY_HOST_PORT; do
    actual="$(wt_env_value "$key" "$file" 2>/dev/null || true)"
    expected="${!key}"
    if [ -n "$actual" ] && [ "$actual" != "$expected" ]; then
      wt_die "$key=$actual conflicts with checkout $WT_CHECKOUT_ID (expected $expected). Preserve the data, correct $file, then retry."
      return 1
    fi
  done
  DATABASE_URL="$db_url" REDIS_URL="$redis_url"
  DR_CLONE_ID="$WT_CLONE_ID" DR_CHECKOUT_ID="$WT_CHECKOUT_ID"
  export DATABASE_URL REDIS_URL DR_CLONE_ID DR_CHECKOUT_ID
}

wt_authorize() {
  local intent="$1" ids runtime_db="${DATABASE_URL:-}" runtime_redis="${REDIS_URL:-}"
  wt_validate_settings || return 1
  wt_validate_runtime_values "$runtime_db" "$runtime_redis" || return 1
  case "$intent" in
    settings) return 0 ;;
    create)
      ids="$(wt_resource_ids "$COMPOSE_PROJECT_NAME")" \
        || { wt_die "Docker ownership information for project $COMPOSE_PROJECT_NAME is unreadable."; return 1; }
      if [ -n "$ids" ]; then
        wt_validate_resources "$COMPOSE_PROJECT_NAME" || return 1
        wt_validate_occupied_service "$COMPOSE_PROJECT_NAME" postgres 5432 "$POSTGRES_HOST_PORT" || return 1
        wt_validate_occupied_service "$COMPOSE_PROJECT_NAME" valkey 6379 "$VALKEY_HOST_PORT"
      else
        wt_assert_ports_vacant
      fi
      ;;
    connect)
      wt_validate_service_publication "$COMPOSE_PROJECT_NAME" postgres 5432 "$POSTGRES_HOST_PORT" || return 1
      wt_validate_service_publication "$COMPOSE_PROJECT_NAME" valkey 6379 "$VALKEY_HOST_PORT"
      ;;
    reuse|destroy) wt_validate_resources "$COMPOSE_PROJECT_NAME" ;;
    *) wt_die "unknown ownership intent: $intent" ;;
  esac
}

wt_compose() {
  local intent="$1"; shift
  wt_authorize "$intent" || return 1
  wt_run_compose "$@"
}

wt_run_compose() {
  DR_CLONE_ID="$WT_CLONE_ID" DR_CHECKOUT_ID="$WT_CHECKOUT_ID" \
    COMPOSE_PROJECT_NAME="$COMPOSE_PROJECT_NAME" POSTGRES_HOST_PORT="$POSTGRES_HOST_PORT" \
    VALKEY_HOST_PORT="$VALKEY_HOST_PORT" docker compose -f "$WT_ROOT/docker-compose.yml" "$@"
}

wt_remove_livekit() {
  wt_expected_env || return 1
  local ids id labels clone checkout
  ids="$(docker ps -aq --filter "label=com.divineruin.clone=$WT_CLONE_ID" --filter "label=com.divineruin.checkout=$WT_CHECKOUT_ID" --filter 'label=divineruin.acceptance=1')" || return 1
  while IFS= read -r id; do
    [ -n "$id" ] || continue
    labels="$(wt_read_labels "$id")" || return 1
    clone="$(printf '%s' "$labels" | wt_label com.divineruin.clone)" || return 1
    checkout="$(printf '%s' "$labels" | wt_label com.divineruin.checkout)" || return 1
    [ "$clone" = "$WT_CLONE_ID" ] && [ "$checkout" = "$WT_CHECKOUT_ID" ] || { wt_die "LiveKit container $id is foreign; refusing removal."; return 1; }
    docker rm -f "$id" || return 1
  done <<< "$ids"
}

wt_live_checkout_ids() {
  local paths path git_dir count=0
  paths="$(git worktree list --porcelain | sed -n 's/^worktree //p')" || return 1
  [ -n "$paths" ] || { wt_die "Git worktree enumeration produced nothing usable."; return 1; }
  while IFS= read -r path; do
    [ -d "$path" ] || { wt_die "registered worktree $path is unavailable; refusing sweep. Restore that checkout, or prune the abandoned registration with 'git worktree prune' (it preserves locked checkouts), then retry."; return 1; }
    git_dir="$(git -C "$path" rev-parse --absolute-git-dir 2>/dev/null)" \
      || { wt_die "worktree $path is still on disk but its Git metadata is unreadable; refusing sweep."; return 1; }
    wt_hash "$(wt_realpath "$git_dir")"
    count=$((count + 1))
  done <<< "$paths"
  [ "$count" -gt 0 ] || { wt_die "Git worktree enumeration produced no reachable checkout identities."; return 1; }
}

wt_sweep_owner() {
  local id="$1" mode="${2:-strict}" kind="${3:-}" scope="${4:-}" labels present
  if ! labels="$(wt_read_labels "$id")"; then
    if [ -n "$kind" ] && present="$(wt_resource_ids_for_kind "$kind" --filter "$scope")"; then
      case $'\n'"$present"$'\n' in
        *$'\n'"$id"$'\n'*) ;;
        *) return 2 ;;
      esac
    fi
    wt_die "ownership labels for $id are unreadable."
    return 1
  fi
  printf '%s' "$labels" | python3 -c '
import json,sys
try:
    labels=json.load(sys.stdin)
    if not isinstance(labels,dict):
        raise ValueError("expected ownership label object")
    if sys.argv[1] == "classify" and not any(k in labels for k in ("com.divineruin.clone", "com.divineruin.checkout")):
        print("unlabelled")
        sys.exit(0)
    pair=[labels[k] for k in ("com.divineruin.clone", "com.divineruin.checkout")]
    if any(not isinstance(v,str) or not v or any(c.isspace() for c in v) for v in pair):
        raise ValueError("missing or invalid ownership")
    print("\t".join(pair))
except (ValueError,TypeError,KeyError) as error:
    print("ownership labels are invalid: " + str(error), file=sys.stderr)
    sys.exit(1)
' "$mode"
}

wt_sweep_candidates() {
  wt_identity || { wt_die "cannot identify this Git clone."; return 1; }
  [ -n "$WT_CLONE_ID" ] || { wt_die "cannot identify this Git clone."; return 1; }
  local projects containers live project resources kind id owner status first clone checkout
  local candidates="" project_containers="" current_containers owned=0 overlap
  local clone_filter="label=com.divineruin.clone=$WT_CLONE_ID"
  projects="$(wt_clone_compose_projects)" || return 1
  containers="$(wt_resource_ids_for_kind container --filter "$clone_filter" --filter 'label=divineruin.acceptance=1')" \
    || { wt_die "acceptance container enumeration failed."; return 1; }
  live="$(wt_live_checkout_ids)" || return 1
  while IFS= read -r project; do
    [ -n "$project" ] || continue
    resources="$(wt_resource_ids "$project" typed)" || { wt_die "project resource enumeration failed."; return 1; }
    first=""
    current_containers=""
    while IFS=' ' read -r kind id; do
      [ -n "$id" ] || continue
      status=0
      owner="$(wt_sweep_owner "$id" classify "$kind" "label=com.docker.compose.project=$project")" || status=$?
      [ "$status" -eq 2 ] && continue
      [ "$status" -eq 0 ] || return 1
      if [ -n "$first" ] && [ "$first" != "$owner" ]; then wt_die "project $project has mixed ownership."; return 1; fi
      first="$owner"
      if [ "$kind" = container ]; then current_containers+="$id"$'\n'; fi
    done <<< "$resources"
    # The resource that led to discovery may have vanished.
    if [ -z "$first" ] || [ "$first" = unlabelled ]; then continue; fi
    IFS=$'\t' read -r clone checkout <<< "$first"
    [ "$clone" = "$WT_CLONE_ID" ] || continue
    owned=$((owned + 1))
    printf '%s\n' "$live" | grep -qxF "$checkout" && continue
    candidates+="compose"$'\t'"$project"$'\t'"$checkout"$'\t0\n'
    project_containers+="$current_containers"
  done <<< "$projects"
  while IFS= read -r id; do
    [ -n "$id" ] || continue
    status=0
    owner="$(wt_sweep_owner "$id" strict container "$clone_filter")" || status=$?
    [ "$status" -eq 2 ] && continue
    [ "$status" -eq 0 ] || return 1
    IFS=$'\t' read -r clone checkout <<< "$owner"
    [ "$clone" = "$WT_CLONE_ID" ] || continue
    owned=$((owned + 1))
    printf '%s\n' "$live" | grep -qxF "$checkout" && continue
    overlap=0
    if printf '%s' "$project_containers" | grep -qxF "$id"; then overlap=1; fi
    candidates+="livekit"$'\t'"$id"$'\t'"$checkout"$'\t'"$overlap"$'\n'
  done <<< "$containers"
  [ "$owned" -gt 0 ] || { wt_die "combined owned inventory produced nothing usable; refusing sweep."; return 1; }
  printf '%s' "$candidates"
}

wt_destroy_candidate() {
  local kind="$1" resource="$2" checkout="$3" overlap="${4:-0}" owner present
  wt_identity || { wt_die "cannot identify this Git clone."; return 1; }
  case "$kind" in
    compose)
      local ids resource_kind id
      wt_validate_resources "$resource" "$WT_CLONE_ID" "$checkout" "" || return 1
      DR_CLONE_ID="$WT_CLONE_ID" DR_CHECKOUT_ID="$checkout" \
        COMPOSE_PROJECT_NAME="$resource" docker compose -f "$WT_ROOT/docker-compose.yml" -p "$resource" down -v || return 1

      # Proof stacks have project labels but no service labels for Compose to match.
      present="$(wt_resource_ids "$resource")" || return 1
      [ -n "$present" ] || return 0
      wt_validate_resources "$resource" "$WT_CLONE_ID" "$checkout" "" || return 1
      for resource_kind in container volume network; do
        ids="$(wt_resource_ids_for_kind "$resource_kind" \
          --filter "label=com.docker.compose.project=$resource" \
          --filter "label=com.divineruin.clone=$WT_CLONE_ID" \
          --filter "label=com.divineruin.checkout=$checkout")" || return 1
        while IFS= read -r id; do
          [ -n "$id" ] || continue
          case "$resource_kind" in
            container) docker rm -f -v "$id" || return 1 ;;
            volume) docker volume rm "$id" || return 1 ;;
            network) docker network rm "$id" || return 1 ;;
          esac
        done <<< "$ids"
      done
      present="$(wt_resource_ids "$resource")" || return 1
      if [ -n "$present" ]; then
        wt_die "compose candidate $resource still has resources after removal"
        return 1
      fi
      ;;
    livekit)
      if [ "$overlap" = 1 ]; then
        present="$(docker ps -aq --filter "id=$resource")" || { wt_die "overlap container existence enumeration failed."; return 1; }
        [ -n "$present" ] || return 0
      fi
      owner="$(wt_sweep_owner "$resource")" || return 1
      [ "$owner" = "$WT_CLONE_ID"$'\t'"$checkout" ] || { wt_die "container $resource ownership changed; refusing removal."; return 1; }
      docker rm -f "$resource" || return 1
      ;;
    *) wt_die "unknown sweep candidate kind: $kind"; return 1 ;;
  esac
}

wt_cli() {
  local command="${1:-}"; shift || true
  case "$command" in
    authorize) wt_authorize "${1:-}" ;;
    authorize-runtime) wt_authorize_runtime "${1:-}" "${2:-}" ;;
    lifecycle-identity) wt_authorize reuse || return 1; wt_lifecycle_identity "$COMPOSE_PROJECT_NAME" ;;
    # 78 is the adapter contract for refusal before Docker. Child exit codes,
    # including pg_isready's ordinary not-ready status, pass through unchanged.
    compose) local intent="${1:-}"; shift; wt_authorize "$intent" || return 78; wt_run_compose "$@" ;;
    expected-env) wt_export_env; printf '%s\n' "WT_PORT_OFFSET=$WT_OFFSET" "COMPOSE_PROJECT_NAME=$COMPOSE_PROJECT_NAME" "POSTGRES_HOST_PORT=$POSTGRES_HOST_PORT" "VALKEY_HOST_PORT=$VALKEY_HOST_PORT" "DATABASE_URL=$DATABASE_URL" "REDIS_URL=$REDIS_URL" "E2E_API_PORT=$E2E_API_PORT" "E2E_APP_PORT=$E2E_APP_PORT" "E2E_WEB_PORT=$E2E_WEB_PORT" "E2E_LH_DEBUG_PORT=$E2E_LH_DEBUG_PORT" "LIVEKIT_ACCEPTANCE_UDP_PORT=$LIVEKIT_ACCEPTANCE_UDP_PORT" "LIVEKIT_ACCEPTANCE_CONTAINER=$LIVEKIT_ACCEPTANCE_CONTAINER" "TYPEGEN_PORT_MIN=$TYPEGEN_PORT_MIN" "TYPEGEN_PORT_MAX=$TYPEGEN_PORT_MAX" ;;
    livekit-env) wt_expected_env; printf '%s\n' "LIVEKIT_ACCEPTANCE_CONTAINER=$LIVEKIT_ACCEPTANCE_CONTAINER" "LIVEKIT_ACCEPTANCE_UDP_PORT=$LIVEKIT_ACCEPTANCE_UDP_PORT" "WT_CLONE_ID=$WT_CLONE_ID" "WT_CHECKOUT_ID=$WT_CHECKOUT_ID" ;;
    sweep-candidates) wt_sweep_candidates ;;
    destroy-candidate) wt_destroy_candidate "${1:-}" "${2:-}" "${3:-}" "${4:-0}" ;;
    *) wt_die "usage: worktree-common.sh {authorize INTENT|authorize-runtime DATABASE_URL [REDIS_URL]|lifecycle-identity|compose INTENT ARGS...|expected-env|livekit-env|sweep-candidates}" ;;
  esac
}

assert_tool_version() {
  local name="$1" expected="$2" observed="$3"
  if [ "$observed" != "$expected" ]; then
    echo "init-worktree: $name $expected is required; found $observed." >&2
    return 1
  fi
}

declared_json_version() {
  local path="$1" field="$2"
  python3 - "$path" "$field" <<'PY'
import json
import sys

value = json.load(open(sys.argv[1]))[sys.argv[2]]
print(value)
PY
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then set -euo pipefail; wt_cli "$@"; fi
