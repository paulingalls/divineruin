#!/usr/bin/env bash
# A recycled PID delays reaping an orphan until that PID is free again.

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
source scripts/worktree-common.sh
if ! wt_identity || [ -z "$WT_CLONE_ID" ]; then
  wt_die "cannot identify this Git clone."
  exit 1
fi

_containers="$(
  docker ps -a --no-trunc --filter "label=com.divineruin.clone=$WT_CLONE_ID" \
    --filter name=divineruin-test- --filter name=dr-test- --format '{{.ID}} {{.Names}}'
)"

[ -z "$_containers" ] && exit 0

_swept=0
while read -r id name; do
  [ -z "$name" ] && continue
  # Acceptance fixtures add a UUID so multiple databases in one process coexist.
  if [[ "$name" =~ ^(divineruin|dr)-test-([0-9]+)-(pg(-[0-9a-f]{32})?|redis)$ ]]; then
    pid="${BASH_REMATCH[2]}"
    # `ps -p` probes existence regardless of process OWNER — unlike `kill -0`,
    # which fails with EPERM (not ESRCH) on another user's PID and would make us
    # wrongly reap a live root/other-user process that recycled the PID. Alive →
    # a run (or recycler) owns it, skip; never kill.
    if ps -p "$pid" >/dev/null 2>&1; then
      continue
    fi
    if docker rm -f -v "$id" >/dev/null 2>&1; then
      echo "  sweep: removed orphan ${name} (owner pid ${pid} dead)"
      _swept=$((_swept + 1))
    fi
  fi
done <<< "$_containers"

[ "$_swept" -gt 0 ] && echo "  sweep: ${_swept} orphan container(s) reaped."
exit 0
