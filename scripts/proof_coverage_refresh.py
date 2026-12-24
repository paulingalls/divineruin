"""Manage the acceptance coverage map from the repository root."""

import argparse
import ast
import fcntl
import json
import os
import runpy
import signal
import subprocess
import tempfile
import time
from collections import defaultdict
from datetime import UTC, datetime
from functools import cache
from pathlib import Path

from proof_coverage_map import (
    MAP,
    OUTPUT_ENV,
    CoverageMap,
    defined_functions,
    load_map,
    measurement_digests,
    ordinary_agent_source,
)
from proof_family_selection import explicit_roots, runtime_closure


def current_inventory():
    generator = runpy.run_path("scripts/generate-proof-declarations.py")
    paths, _, resolved = generator["python_graph"]()
    graph = resolved["graph"]

    @cache
    def load_roots(path):
        return explicit_roots(path, graph)

    partitions = generator["acceptance_partitions"]()
    preferred = {path: runtime_closure(path, graph, load_roots) for path in partitions}
    tasks = {
        generator["acceptance_name"](path, suffix): {
            "path": path,
            "preferred": preferred[path],
        }
        for path, parts in partitions.items()
        for suffix, _, _ in parts
    }
    sources = {path for path in paths if ordinary_agent_source(path)}
    if not tasks or not sources:
        raise ValueError("empty current acceptance task or ordinary source inventory")
    return measurement_digests(tasks), sources


def function_regions(source):
    from coverage.regions import code_regions

    text = Path(source).read_text()
    for node in ast.walk(ast.parse(text, filename=source)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.lineno == node.body[0].lineno:
            body = node.body[0]
            if (
                len(node.body) == 1
                and isinstance(body, ast.Expr)
                and isinstance(body.value, ast.Constant)
                and body.value.value is Ellipsis
            ):
                continue
            raise ValueError(f"{source}:{node.lineno}: coverage cannot distinguish an inline function body")
    return [(region.name, region.lines - {region.start}) for region in code_regions(text) if region.kind == "function"]


def reduce(directory, tasks, sources, *, partial=False):
    from coverage import CoverageData

    receipts = {file.stem for file in directory.glob("*.json")}
    missing = tasks.keys() - receipts
    extra = receipts - tasks.keys()
    minimum = (4 * len(tasks) + 4) // 5 if partial else len(tasks)
    if not receipts or len(receipts) < minimum or extra:
        raise ValueError(
            f"incomplete coverage receipts: got {len(receipts)}, need at least {minimum} of {len(tasks)}, "
            f"missing={sorted(missing)}, extra={sorted(extra)}"
        )
    if missing:
        print(
            f"Coverage receipts: {len(receipts)}/{len(tasks)}; {len(missing)} missing: {sorted(missing)}",
            flush=True,
        )
    functions = defaultdict(lambda: defaultdict(set))
    regions = {}
    for task in sorted(receipts):
        receipt = json.loads((directory / (task + ".json")).read_text())
        root = Path(receipt["root"])
        if receipt["task"] != task or not root.is_absolute():
            raise ValueError(f"{task}: invalid coverage receipt")
        data_path = directory / (task + ".coverage")
        if not data_path.is_file() or not data_path.stat().st_size:
            raise ValueError(f"{task}: missing coverage data")
        data = CoverageData(basename=str(data_path))
        data.read()
        for filename in data.measured_files():
            path = Path(filename)
            if not path.is_relative_to(root):
                raise ValueError(f"{task}: coverage path outside task root: {filename}")
            source = path.relative_to(root).as_posix()
            if source not in sources:
                continue
            if source not in regions:
                regions[source] = function_regions(source)
            executed = set(data.lines(filename))
            for name, lines in regions[source]:
                if executed & lines:
                    functions[source][name].add(task)
    if not functions:
        raise ValueError("coverage run produced no executed ordinary agent functions")
    defined = {source: {name for name, _ in regions[source]} for source in functions}
    for source, names in defined.items():
        if defined_functions(source) != names:
            raise ValueError(f"{source}: declaration function names disagree with coverage regions")
    return CoverageMap(
        datetime.now(UTC),
        {task: tasks[task] for task in receipts},
        dict(functions),
        defined,
    )


def generate():
    with tempfile.TemporaryDirectory(prefix="proof-coverage-declarations-") as directory:
        subprocess.run(
            ["python3", "scripts/generate-proof-declarations.py"],
            env={**os.environ, "PROOF_DECLARATIONS": directory},
            check=True,
        )


def blank_map():
    old = load_map()
    CoverageMap(old.generated_at, {}, {}, {}).write(MAP)


def restore_map(original):
    temporary = MAP.with_suffix(".tmp")
    temporary.write_bytes(original)
    temporary.replace(MAP)


def write_reduced_map(directory, tasks, sources, *, partial=False):
    started = time.monotonic()
    candidate = directory / MAP.name
    coverage = reduce(directory, tasks, sources, partial=partial)
    original = MAP.read_bytes()
    try:
        coverage.write(MAP)
        generate()
    finally:
        restore_map(original)
    coverage.write(candidate)
    print(
        f"Reduced {len(coverage.tasks)} acceptance tasks in {time.monotonic() - started:.2f}s. Candidate map: {candidate}",
        flush=True,
    )
    return coverage


def refresh(directory, tasks, sources):
    original = MAP.read_bytes()
    try:
        blank_map()
        subprocess.run(
            ["bunx", "proof", "run", "--fresh", "--tasks", *sorted(tasks)],
            env={
                **os.environ,
                OUTPUT_ENV: str(directory),
                "ALLOW_PAID_TESTS": "",
                "REQUIRE_REAL_LLM": "",
                "REQUIRE_DOCKER": "1",
                "TESTCONTAINERS_RYUK_DISABLED": "true",
            },
            check=True,
        )
        coverage = write_reduced_map(directory, tasks, sources)
    finally:
        restore_map(original)
    coverage.write(MAP)


def interrupted(signum, _frame):
    raise SystemExit(128 + signum)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["refresh", "prune", "blank", "reduce-super"])
    parser.add_argument("--directory", type=Path)
    args = parser.parse_args()
    if args.action == "reduce-super" and (args.directory is None or not args.directory.is_dir()):
        parser.error("reduce-super requires --directory pointing to an existing coverage directory")
    signal.signal(signal.SIGTERM, interrupted)
    lock_path = subprocess.check_output(["git", "rev-parse", "--git-path", "proof-coverage.lock"], text=True).strip()
    with Path(lock_path).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action == "blank":
            blank_map()
            return
        tasks, sources = current_inventory()
        if args.action == "prune":
            current = load_map()
            current.prune(tasks.keys(), sources).write(MAP)
        elif args.action == "reduce-super":
            write_reduced_map(args.directory.resolve(), tasks, sources, partial=True)
        else:
            directory = args.directory.resolve() if args.directory else Path(tempfile.mkdtemp(prefix="proof-coverage-"))
            if args.directory:
                directory.mkdir()
            refresh(directory, tasks, sources)


if __name__ == "__main__":
    main()
