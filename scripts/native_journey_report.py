"""Summarize the last native journey passes from retained super logs."""

import json
import re
import sys
from datetime import datetime
from pathlib import Path

LOG_NAME = re.compile(r"super-(\d{8}-\d{6})-\d+\.log")
OUTCOME = re.compile(
    r"(?:(native-[^\s:]+): )?"
    r"([\w-]+\.yaml) (PASS|FAIL|NOT RUN|SCHEDULED SKIP)(?: (\S+))?"
)
OVERDUE_AFTER = 48 * 60 * 60


def journey_times(
    directory: Path, platforms: dict[str, set[str]], task_platforms: dict[str, str]
) -> tuple[dict[tuple[str, str], float], dict[tuple[str, str], float]]:
    """Return when each journey was first listed on a platform and when it last passed there."""
    listed: dict[tuple[str, str], float] = {}
    passes: dict[tuple[str, str], float] = {}
    for path in directory.iterdir():
        name = LOG_NAME.fullmatch(path.name)
        if not name:
            continue
        started = datetime.strptime(name[1], "%Y%m%d-%H%M%S").timestamp()
        with path.open(encoding="utf-8", errors="replace") as log:
            for line in log:
                match = OUTCOME.fullmatch(line.rstrip("\n"))
                if not match:
                    continue
                task, flow, outcome, stamp = match.groups()
                if task is None:
                    platform = "iOS"
                elif task == "native-maestro[android]":
                    platform = "Android"
                elif task in task_platforms:
                    platform = task_platforms[task]
                else:
                    raise ValueError(f"{path.name}: unknown native task {task}")
                if platform not in platforms.get(flow, ()):
                    continue
                cell = (flow, platform)
                listed[cell] = min(started, listed.get(cell, started))
                if outcome != "PASS":
                    continue
                completed = started
                if stamp:
                    try:
                        instant = datetime.fromisoformat(
                            stamp.removesuffix("Z") + "+00:00" if stamp.endswith("Z") else stamp
                        )
                    except ValueError:
                        continue
                    if instant.utcoffset() is None:
                        continue
                    completed = instant.timestamp()
                passes[cell] = max(completed, passes.get(cell, completed))
    return listed, passes


def report(directory: Path, end: int) -> int:
    payload = json.load(sys.stdin)
    roster = payload["roster"]
    if not roster:
        raise ValueError("Native journey roster is empty")
    platforms = {row["file"]: {"iOS", "Android"} if row["android"] else {"iOS"} for row in roster}
    labels = {"ios": "iOS", "android": "Android"}
    task_platforms = {task: labels[platform] for task, platform in payload["tasks"].items()}
    listed, passes = journey_times(directory, platforms, task_platforms)
    overdue = False
    for flow, supported in platforms.items():
        cells = []
        for platform in ("iOS", "Android"):
            completed = passes.get((flow, platform))
            if platform not in supported:
                cells.append(f"{platform}: iOS only")
            elif completed is None:
                stale = end - listed.get((flow, platform), end) > OVERDUE_AFTER
                overdue |= stale
                cells.append(f"{platform}: no pass yet" + (" OVERDUE" if stale else ""))
            else:
                stale = end - completed > OVERDUE_AFTER
                overdue |= stale
                stamp = datetime.fromtimestamp(completed).astimezone().isoformat(timespec="seconds")
                cells.append(f"{platform}: {stamp}" + (" OVERDUE" if stale else ""))
        print(f"Native last pass: {flow}: " + " | ".join(cells))
    return int(overdue)


if __name__ == "__main__":
    raise SystemExit(report(Path(sys.argv[1]), int(sys.argv[2])))
