#!/usr/bin/env bash
set -euo pipefail

REPORTER="$(cd "$(dirname "$0")" && pwd -P)/super-report.sh"
TARGET="${SUPER_WORKTREE:-$HOME/.xp/super/divineruin-super}"
mkdir -p "$(dirname "$TARGET")"
TARGET="$(cd "$(dirname "$TARGET")" && pwd -P)/$(basename "$TARGET")"
ART="$(dirname "$TARGET")/flake-artifacts"
mkdir -p "$ART"
STARTED="$(date +%Y-%m-%d-%H%M%S)"
NATIVE_NIGHT="${STARTED:0:10}"
LOG="$ART/super-${NATIVE_NIGHT//-/}-${STARTED:11}-$$.log"
TESTED=unresolved
MAP=scripts/proof-coverage-map.json
REFRESH_BRANCH=automation/agent-coverage-map
COVERAGE_STARTED=0
# prepare runs in a subshell; this file tells finish that the clone validated and a stack may exist.
STACK_MARK="$ART/.stack-$$"
rm -f "$STACK_MARK"
touch "$LOG"
echo "Super log: $LOG"

finish() {
  local status=$?
  trap - EXIT
  if [ "$COVERAGE_STARTED" -eq 1 ]; then
    if ! git -C "$TARGET" restore --source=HEAD --staged --worktree -- "$MAP" >>"$LOG" 2>&1; then
      echo "ERROR: coverage map restoration failed; log: $LOG" | tee -a "$LOG" >&2
      status=1
    fi
  fi
  if [ -e "$STACK_MARK" ]; then
    rm -f "$STACK_MARK"
    if ! (cd "$TARGET" && bash scripts/teardown-worktree.sh --force) >>"$LOG" 2>&1; then
      echo "ERROR: super stack teardown failed; log: $LOG" | tee -a "$LOG" >&2
      status=1
    fi
  fi
  if ! printf 'summary: super status=%s commit=%s log=%s\n' "$status" "$TESTED" "$LOG" | tee -a "$LOG"; then
    status=1
  fi
  if [ "$status" -ne 0 ]; then
    if ! bash "$REPORTER" "$LOG" "$TESTED" >>"$LOG" 2>&1; then
      echo "ERROR: super issue filing failed" | tee -a "$LOG" >&2
    fi
    if ! osascript - "$LOG" >>"$LOG" 2>&1 <<'APPLESCRIPT'
on run argv
  display notification ("Failed; log: " & item 1 of argv) with title "Divine Ruin super tests"
end run
APPLESCRIPT
    then
      echo "ERROR: macOS notification delivery failed; log: $LOG" | tee -a "$LOG" >&2
    fi
  fi
  exit "$status"
}
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

exec 9>"$TARGET.lock"
if ! /usr/bin/lockf -s -t 0 9; then
  echo "ERROR: another super run holds $TARGET.lock" | tee -a "$LOG" >&2
  exit 1
fi

export ALLOW_PAID_TESTS= REQUIRE_REAL_LLM=
export REQUIRE_DOCKER=1 TESTCONTAINERS_RYUK_DISABLED=true
# Git hooks can export repository-local variables that override the target directory.
unset $(git rev-parse --local-env-vars)
export WT_PORT_OFFSET="${SUPER_PORT_OFFSET:-9000}"
unset COMPOSE_PROJECT_NAME POSTGRES_HOST_PORT VALKEY_HOST_PORT
unset PROOF_AGENT_COVERAGE_DIR DATABASE_URL REDIS_URL E2E_API_PORT E2E_APP_PORT E2E_WEB_PORT E2E_LH_DEBUG_PORT
unset LIVEKIT_ACCEPTANCE_UDP_PORT LIVEKIT_ACCEPTANCE_CONTAINER TYPEGEN_PORT_MIN TYPEGEN_PORT_MAX

validate_clone() {
  local remote="$1" root git_dir common_dir origin changes
  if ! root="$(git rev-parse --show-toplevel)" || [ "$root" != "$TARGET" ]; then
    echo "ERROR: $TARGET is not a repository root" >&2
    return 1
  fi
  git_dir="$(git rev-parse --absolute-git-dir)"
  common_dir="$(git rev-parse --path-format=absolute --git-common-dir)"
  if [ "$git_dir" != "$common_dir" ]; then
    echo "ERROR: $TARGET is a linked worktree" >&2
    return 1
  fi
  if ! origin="$(git remote get-url origin)" || [ "$origin" != "$remote" ]; then
    echo "ERROR: $TARGET origin URL does not match SUPER_REMOTE" >&2
    return 1
  fi
  if ! changes="$(git status --porcelain --untracked-files=no)"; then
    echo "ERROR: cannot check tracked status of $TARGET" >&2
    return 1
  fi
  if [ -n "$changes" ]; then
    echo "ERROR: $TARGET has tracked changes" >&2
    return 1
  fi
}

prune_artifacts() {
  local cutoff="+604800s"
  if [ -d "$TARGET/flake-artifacts" ]; then
    find -P "$TARGET/flake-artifacts" -mindepth 1 -maxdepth 1 -mtime "$cutoff" -exec rm -rf -- {} +
  fi
  find -P "$ART" -mindepth 1 -maxdepth 1 -type d -name 'super-*-coverage' -mtime "$cutoff" -exec rm -rf -- {} +
}

prepare() {
  [ "$#" -le 1 ] || { echo "Usage: $0 [ref]" >&2; return 1; }
  local remote="${SUPER_REMOTE:-}" ref="${1:-origin/develop}" script_root root commit develop
  if [ -z "$remote" ]; then
    script_root="$(cd "$(dirname "$0")/.." && pwd -P)"
    if ! root="$(git -C "$script_root" rev-parse --show-toplevel)" || [ "$root" != "$script_root" ]; then
      echo "ERROR: set SUPER_REMOTE when running outside the script's checkout" >&2
      return 1
    fi
    if ! remote="$(git -C "$script_root" remote get-url origin)"; then
      echo "ERROR: set SUPER_REMOTE or configure origin in $script_root" >&2
      return 1
    fi
  fi
  docker info >/dev/null
  if [ ! -e "$TARGET" ] && [ ! -L "$TARGET" ]; then
    git clone -- "$remote" "$TARGET"
  fi
  cd "$TARGET"
  validate_clone "$remote"
  prune_artifacts
  touch "$STACK_MARK"
  git fetch --prune origin
  commit="$(git rev-parse --verify --end-of-options "${ref}^{commit}")"
  develop="$(git rev-parse --verify refs/remotes/origin/develop)"
  echo "Clone: $TARGET; origin/develop: $develop; ref: $ref"
  git checkout --detach "$commit"
  echo "Target: $TARGET; detached HEAD: $(git rev-parse HEAD)"
  echo "Checkout identity: $(git rev-parse --absolute-git-dir)"
  echo "Provider artifacts: $TARGET/flake-artifacts"
  bash scripts/init-worktree.sh
}

publish_map() {
  local candidate="$1" pending_url="$2" old_oid="$3"
  local remote_ref="refs/heads/$REFRESH_BRANCH" changed
  local body="Coverage from successful acceptance tasks in the nightly fresh super run of $TESTED. Tasks without a receipt remain fallback readers."
  cp "$candidate" "$MAP"
  git add -- "$MAP"
  git -c core.hooksPath=.githooks commit -m "Refresh agent acceptance coverage map" \
    -m "Generated from successful acceptance receipts in a fresh super run of $TESTED. This data refresh has no behavioral change to reproduce."
  changed="$(git diff-tree --no-commit-id --name-only -r HEAD)"
  if [ "$changed" != "$MAP" ]; then
    echo "ERROR: expected a map-only refresh commit, got: $changed" >&2
    return 1
  fi
  git -c core.hooksPath=.githooks push --force-with-lease="$remote_ref:$old_oid" origin "HEAD:$remote_ref"
  if [ -z "$pending_url" ]; then
    pending_url="$(gh pr create --base develop --head "$REFRESH_BRANCH" \
      --title "Refresh agent acceptance coverage map" \
      --body "$body")"
  else
    gh pr edit "$pending_url" --body "$body"
  fi
  echo "Coverage PR: $pending_url (tested $TESTED)"
}

set +e
(set -e; prepare "$@") 2>&1 | tee -a "$LOG"
statuses=("${PIPESTATUS[@]}")
set -e
[ "${statuses[0]}" -eq 0 ] || exit "${statuses[0]}"
[ "${statuses[1]}" -eq 0 ] || exit "${statuses[1]}"
TESTED="$(git -C "$TARGET" rev-parse HEAD)"
cd "$TARGET"
pending_url=
old_oid=
if [ "$#" -eq 0 ]; then
  pending="$(gh pr list --state open --head "$REFRESH_BRANCH" --base develop --limit 2 \
    --json headRefOid,url --jq '.[] | [.headRefOid, .url] | @tsv' 2>>"$LOG")"
  tracking_ref="refs/remotes/origin/$REFRESH_BRANCH"
  if git show-ref --verify --quiet "$tracking_ref"; then
    old_oid="$(git rev-parse "$tracking_ref")"
  fi
  if [ -n "$pending" ]; then
    if [[ "$pending" == *$'\n'* ]]; then
      echo "ERROR: multiple open coverage-map PRs" | tee -a "$LOG" >&2
      exit 1
    fi
    IFS=$'\t' read -r pending_oid pending_url <<<"$pending"
    if [ "$pending_oid" != "$old_oid" ]; then
      echo "ERROR: coverage-map PR changed since fetch" | tee -a "$LOG" >&2
      exit 1
    fi
  fi
  coverage_dir="${LOG%.log}-coverage"
  mkdir "$coverage_dir"
  COVERAGE_STARTED=1
  export PROOF_AGENT_COVERAGE_DIR="$coverage_dir"
fi
NATIVE_BUILD_RUN_ID="$(uuidgen)"
export NATIVE_BUILD_RUN_ID NATIVE_NIGHT
set +e
bunx proof run --fresh --set super 2>&1 | tee -a "$LOG"
statuses=("${PIPESTATUS[@]}")
set -e
proof_status="${statuses[0]}"
[ "${statuses[1]}" -eq 0 ] || exit "${statuses[1]}"
refresh_status=0
if [ "$COVERAGE_STARTED" -eq 1 ]; then
  set +e
  (
    set -e
    uv run --frozen --project apps/agent python scripts/proof_coverage_refresh.py \
      reduce-super --directory "$coverage_dir"
    publish_map "$coverage_dir/$(basename "$MAP")" "$pending_url" "$old_oid"
  ) >>"$LOG" 2>&1
  refresh_status=$?
  set -e
fi
ended="$(date +%s)"
set +e
(
  set -o pipefail
  bun --no-env-file scripts/native-maestro-flows.ts |
    python3 scripts/native_journey_report.py "$ART" "$ended"
) 2>&1 | tee -a "$LOG"
statuses=("${PIPESTATUS[@]}")
set -e
[ "${statuses[1]}" -eq 0 ] || exit "${statuses[1]}"
[ "$proof_status" -eq 0 ] || exit "$proof_status"
[ "$refresh_status" -eq 0 ] || exit "$refresh_status"
exit "${statuses[0]}"
