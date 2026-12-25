#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -ne 2 ] || [ ! -f "$1" ] || [ ! -r "$1" ] || [ -z "$2" ]; then
  echo "Usage: $0 <readable super log> <tested commit>" >&2
  exit 1
fi

remote="${SUPER_REMOTE:-}"
if [ -z "$remote" ]; then
  script_root="$(cd "$(dirname "$0")/.." && pwd -P)"
  remote="$(git -C "$script_root" remote get-url origin)"
fi

body="$(python3 - "$1" "$2" <<'PY'
import os
import re
import sys

log, commit = sys.argv[1:]
home = os.path.expanduser("~")
log_path = os.path.abspath(log)
error_prefix = re.compile(r"^(?:ERROR|Error|[\w.]*(?:Error|Exception)):")
traceback_final = re.compile(r"^[\w.]+(?::.*)?$")
red_task = re.compile(r"^red ([^\s;]+)")
super_summary = re.compile(r"^(summary: super status=\d+ commit=\S+) log=")
records = []
overdue = []
first_error = None
in_traceback = False

with open(log, encoding="utf-8", errors="replace") as saved:
    for raw_line in saved:
        line = raw_line.rstrip("\n")
        if line.startswith("Native last pass: ") and (
            line.endswith(" OVERDUE") or " OVERDUE | " in line
        ):
            overdue.append(line)
        elif line.startswith("summary:"):
            summary = super_summary.match(line)
            records.append(("summary", summary[1] if summary else line))
        elif match := red_task.match(line):
            records.append(("task", f"red {match[1]}"))

        if first_error is None:
            if line == "Traceback (most recent call last):":
                in_traceback = True
            elif line and not line[0].isspace():
                if error_prefix.match(line) or (in_traceback and traceback_final.fullmatch(line)):
                    first_error = line
                in_traceback = False

lines = [f"Tested commit: {commit}", f"Saved log: {log_path}"]
if first_error is not None:
    lines.append(first_error)

lines.extend(overdue[: 39 - len(lines)])
available = 40 - len(lines)
if len(records) > available:
    available -= 1
    omitted = records[available:]
    tasks = sum(kind == "task" for kind, _ in omitted)
    omission = f"Omitted {tasks} red tasks and {len(omitted) - tasks} summaries. See saved log above."
else:
    omission = None
lines.extend(line for _, line in records[:available])
if omission:
    lines.append(omission)

for line in lines:
    line = line.replace(home, "~")
    print(line if len(line) <= 500 else line[:497] + "...")
PY
)"

# The saved log is local. Scan the selected diagnostics before posting to the public repo.
printf '%s\n' "$body" | gitleaks stdin --no-banner --redact=100

issue="$(gh issue list -R "$remote" --state open --label super-red --limit 1 \
  --json number --jq '.[0].number // empty')"
if [ -n "$issue" ]; then
  gh issue comment "$issue" -R "$remote" --body "$body"
else
  gh label create super-red -R "$remote" --force
  gh issue create -R "$remote" --label super-red --title "Nightly super test failed" --body "$body"
fi
