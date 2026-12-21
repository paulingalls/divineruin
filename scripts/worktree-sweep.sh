#!/usr/bin/env bash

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
