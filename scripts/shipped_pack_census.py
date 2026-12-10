"""Inventory Python and TypeScript files still waiting to migrate to the engine fixture pack."""

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
BUN_PROJECTS = {"server", "mobile", "shared", "scripts"}
REQUIRED_UNIT_SLICES = {
    "root",
    "combat",
    "companion",
    "database",
    "guest_downtime",
    "handoff",
    "mutation_tools",
    "rules",
    "session_lifecycle",
    "strict_tools",
    "tools",
    "voice_replay",
    "worker_suite",
}


def python_files(tests: Path) -> set[Path]:
    listed = subprocess.check_output(
        [
            "git",
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
            "--",
            str(tests),
        ],
        text=True,
    )
    return {Path(name) for name in listed.split("\0") if re.fullmatch(r"test_.*\.py", Path(name).name)}


def proof_tasks() -> dict:
    with TemporaryDirectory() as output:
        subprocess.run(
            [sys.executable, "scripts/generate-proof-declarations.py"],
            env={**os.environ, "PROOF_DECLARATIONS": output},
            check=True,
        )
        return json.loads(Path(output, "python.yaml").read_text())["tasks"]


def proof_files(tasks: dict) -> tuple[dict[Path, str], dict[Path, str]]:
    unit = {}
    acceptance = {}
    for name, task in tasks.items():
        if name.startswith("agent-pytest-"):
            kind = unit
        elif name.startswith("agent-acceptance:"):
            kind = acceptance
        else:
            continue
        arguments = shlex.split(task["run"])
        files = [word.split("::", 1)[0] for word in arguments if word.startswith("tests/")]
        if not files or (kind is acceptance and len(files) != 1):
            raise ValueError(f"{name}: missing or malformed Python file targets")
        for file in files:
            path = Path("apps/agent", file)
            if path in kind and (kind is unit or kind[path] != path.stem):
                raise ValueError(f"{name}: duplicate assignment for {path}")
            if kind is acceptance and name.split(":")[1] != path.stem:
                raise ValueError(f"{name}: target and task disagree")
            kind[path] = name.removeprefix("agent-pytest-") if kind is unit else path.stem
    return unit, acceptance


def python_census(family_filter: str | None, tasks: dict) -> int:
    try:
        from pack_selection import (
            ACCEPTANCE,
            PAID_MARKS,
            TESTS,
            default_test_pack,
            file_marks,
            file_pack,
            test_files,
        )
    except ImportError as error:
        raise ValueError("unflipped tree: missing test-pack selection API") from error

    if (ROOT / default_test_pack()).resolve() != ROOT / "games/fixture":
        raise ValueError("unflipped tree: the Python default is not the fixture pack")

    from proof_family_selection import content_inventory, load_families, matches

    files = python_files(TESTS)
    walked = set(test_files(TESTS))
    if not files or files != walked:
        raise ValueError(f"incomplete Python file inventory: {sorted(files ^ walked)}")
    if unreadable := sorted(path for path in files if not path.stat().st_mode & 0o444):
        raise ValueError(f"unreadable Python files: {unreadable}")
    families = load_families(content_inventory())
    counts = Counter()
    pending = {}
    units, deterministic = set(), set()
    for path in sorted(files):
        marks = file_marks(path)
        if path.is_relative_to(ACCEPTANCE):
            owners = [name for name, family in families.items() if matches(family["tests"], str(path))]
            if len(owners) != 1:
                raise ValueError(f"{path}: expected one acceptance family, found {owners}")
            family = owners[0]
            if not marks & PAID_MARKS:
                deterministic.add(path)
        else:
            directory = path.relative_to(TESTS).parent
            family = f"unit:{directory.parts[0] if directory.parts else 'root'}"
            units.add(path)
        counts[family] += 1
        if "shipped_pack_pending" in marks:
            pending.setdefault(family, []).append((path, bool(marks & PAID_MARKS)))

    required = {f"unit:{slice_name}" for slice_name in REQUIRED_UNIT_SLICES}
    required |= set(families) - {"mobile-e2e", "web-e2e"}
    if missing := required - counts.keys():
        raise ValueError(f"empty required families: {sorted(missing)}")
    if family_filter and family_filter not in counts:
        raise ValueError(f"unknown or empty family: {family_filter}")

    unit_proof, acceptance_proof = proof_files(tasks)
    for kind, actual, planned in (
        ("unit", units, unit_proof),
        ("acceptance", deterministic, acceptance_proof),
    ):
        if actual != planned.keys():
            raise ValueError(f"{kind} execution inventory mismatch: {sorted(actual ^ planned.keys())}")
    for path, pack_name in unit_proof.items():
        if file_pack(path).rsplit("/", 1)[1] != pack_name:
            raise ValueError(f"unit execution selects the wrong pack for {path}")

    total = paid = 0
    for family in sorted(counts):
        if family_filter and family_filter != family:
            continue
        rows = pending.get(family, [])
        total += len(rows)
        paid += sum(unobserved for _, unobserved in rows)
        print(f"{family}: {len(rows)} pending / {counts[family]} files")
        for path, unobserved in rows:
            suffix = " (unobserved (paid))" if unobserved else ""
            print(f"  {path}{suffix}")
    print(f"Python pending: {total} ({paid} unobserved (paid))")
    return total


def bun_census(family_filter: str | None, tasks: dict) -> int:
    bun_tasks = json.loads(Path("scripts/proof-bun-tasks.json").read_text())
    inventory = json.loads(
        subprocess.check_output(
            ["bun", "scripts/shipped-pack-census.ts"],
            input=json.dumps(
                {
                    name: {
                        "needs": task.get("needs", []),
                        "args": shlex.split(task["run"]),
                        "owned": [
                            entry["imports-of"]
                            for entry in task["inputs"]
                            if isinstance(entry, dict) and "imports-of" in entry
                        ],
                    }
                    for name, task in tasks.items()
                    if name in bun_tasks
                }
            ),
            text=True,
        )
    )
    total = 0
    for project, rows in sorted(inventory.items()):
        if family_filter and family_filter != project:
            continue
        total += len(rows["pending"])
        print(f"{project}: {len(rows['pending'])} pending / {rows['total']} files")
        for path in rows["pending"]:
            print(f"  {path}")
    print(f"TypeScript pending: {total}")
    return total


def census(family_filter: str | None, expected: int | None) -> int:
    tasks = proof_tasks()
    total = 0
    if family_filter not in BUN_PROJECTS:
        total += python_census(family_filter, tasks)
    if family_filter is None or family_filter in BUN_PROJECTS:
        total += bun_census(family_filter, tasks)
    if expected is not None and total != expected:
        print(f"Expected {expected} pending, found {total}", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family")
    parser.add_argument("--expect", type=int)
    args = parser.parse_args()
    if args.expect is not None and args.expect < 0:
        parser.error("--expect must be nonnegative")
    os.chdir(ROOT)
    try:
        return census(args.family, args.expect)
    except (OSError, ValueError, SyntaxError, subprocess.CalledProcessError) as error:
        print(f"shipped pack census: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
