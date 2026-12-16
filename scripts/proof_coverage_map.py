"""Read and apply the weekly agent acceptance coverage map."""

import ast
import json
import re
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from hashlib import sha256
from pathlib import Path

from proof_source_cache import source_ast

MAP = Path("scripts/proof-coverage-map.json")
COLLECTOR = "scripts/proof_coverage_collect.py"
OUTPUT_ENV = "PROOF_AGENT_COVERAGE_DIR"
TASK_PREFIX = "agent-acceptance:"
DEFINED_FUNCTIONS = "<defined-functions>"
# The measured maximum, 5, preserves full coverage. Only combat_martial.py and
# db_mutations.py need a fifth combat representative, adding a few seconds when they change.
COVER_BUDGET = 5


def scenario_files(entry):
    return {
        (Path(entry).parent / arg.value).as_posix()
        for call in ast.walk(source_ast(entry))
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "scenarios"
        for arg in call.args
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
    }


def measurement_paths(inventory):
    tests = {task: meta for task, meta in inventory.items() if task.startswith(TASK_PREFIX)}
    readers = Counter(path for meta in tests.values() for path in meta["preferred"] | {meta["path"]})
    return {
        task: {meta["path"]}
        | scenario_files(meta["path"])
        | {
            path
            for path in meta["preferred"]
            if path.startswith("apps/agent/tests/")
            and path.endswith(".py")
            and Path(path).name not in {"__init__.py", "conftest.py"}
            and readers[path] <= 3
        }
        for task, meta in tests.items()
    }


def measurement_digest(paths, file_digests):
    pairs = [(path, file_digests[path]) for path in sorted(paths)]
    return sha256(json.dumps(pairs, separators=(",", ":")).encode()).hexdigest()


def measurement_digests(inventory):
    paths = measurement_paths(inventory)
    files = {path: sha256(Path(path).read_bytes()).hexdigest() for path in set().union(*paths.values())}
    return {task: measurement_digest(inputs, files) for task, inputs in paths.items()}


def ordinary_agent_source(source):
    path = Path(source)
    return (
        path.as_posix() == source
        and path.parts[:2] == ("apps", "agent")
        and ".." not in path.parts
        and not any(part.startswith(".") for part in path.parts)
        and path.parts[2:3] != ("tests",)
        and path.suffix == ".py"
    )


@cache
def defined_functions(source: str) -> frozenset[str]:
    def visit(node: ast.AST, prefix: str) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            name = prefix + node.name
            if not isinstance(node, ast.ClassDef):
                names.add(name)
            prefix = name + "."
        # Match coverage.py's RegionFinder without requiring coverage in the generator.
        for field in ("body", "orelse", "finalbody", "handlers", "cases"):
            for child in getattr(node, field, ()):
                visit(child, prefix)

    names: set[str] = set()
    visit(source_ast(source), "")
    return frozenset(names)


def task_order(inventory, task):
    return len(inventory[task]["closure"]), inventory[task]["path"], task


def first_reader(inventory, candidates):
    return min(candidates, key=lambda task: task_order(inventory, task))


def ordinary_candidates(inventory, source, reaching):
    direct = {task for task in reaching if source in inventory[task]["direct"]}
    preferred = {task for task in reaching if source in inventory[task]["preferred"]}
    return direct or preferred or reaching


def covers(functions, tasks):
    return {function for function, readers in functions.items() if readers & tasks}


@dataclass
class CoverageMap:
    generated_at: datetime
    tasks: dict[str, str]
    sources: dict[str, dict[str, set[str]]]
    defined: dict[str, set[str]]

    def prune(self, tasks, sources):
        kept = self.tasks.keys() & tasks
        retained = self.sources.keys() & sources if kept else set()
        return CoverageMap(
            self.generated_at,
            {task: self.tasks[task] for task in kept},
            {
                source: {name: readers & kept for name, readers in self.sources[source].items() if readers & kept}
                for source in retained
            },
            {source: self.defined[source] for source in retained},
        )

    def write(self, path):
        data = {
            "generated_at": self.generated_at.astimezone(UTC).isoformat(),
            "tasks": dict(sorted(self.tasks.items())),
            **{
                source: {
                    DEFINED_FUNCTIONS: sorted(self.defined[source]),
                    **{name: sorted(tasks) for name, tasks in sorted(functions.items())},
                }
                for source, functions in sorted(self.sources.items())
            },
        }
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, indent=2) + "\n")
        temporary.replace(path)

    def validate(self, tasks, sources):
        stale_tasks = self.tasks.keys() - tasks
        stale_sources = self.sources.keys() - sources
        if stale_tasks or stale_sources:
            raise ValueError(
                f"{MAP}: stale tasks={sorted(stale_tasks)}, stale sources={sorted(stale_sources)}. "
                "Run python3 scripts/proof_coverage_refresh.py prune."
            )

    def select(self, source, inventory, reaching, required):
        functions, mapped, fallbacks = self.family(source, inventory, reaching, required)
        return greedy_cover(inventory, functions, mapped, required) | fallbacks

    def audit(self, source, family, inventory, reaching, selected, required):
        functions, _, fallbacks = self.family(source, inventory, reaching, required)
        audit_cover(source, family, functions, selected, required, fallbacks)

    def family(self, source, inventory, reaching, required):
        acceptance = {task for task in reaching if task.startswith(TASK_PREFIX)}
        if acceptance and (source not in self.sources or defined_functions(source) - self.defined[source]):
            return {}, set(), acceptance

        mapped = {
            task for task in acceptance & self.tasks.keys() if self.tasks[task] == inventory[task]["measurement_digest"]
        }
        functions = {
            name: readers & mapped for name, readers in self.sources.get(source, {}).items() if readers & mapped
        }
        fallbacks = acceptance - mapped
        if not functions and not required and not fallbacks:
            candidates = ordinary_candidates(inventory, source, reaching)
            fallbacks.add(first_reader(inventory, candidates))
        return functions, mapped, fallbacks


def load_map(path=MAP):
    payload = json.loads(path.read_text())
    if not isinstance(payload, dict) or not {"generated_at", "tasks"} <= payload.keys():
        raise ValueError(f"{path}: expected generated_at, tasks and agent source entries")
    generated_at = datetime.fromisoformat(payload["generated_at"])
    if generated_at.utcoffset() is None:
        raise ValueError(f"{path}: generated_at requires a UTC offset")
    tasks = task_digests(payload["tasks"], path)
    sources = payload.keys() - {"generated_at", "tasks"}
    if not tasks and sources:
        raise ValueError(f"{path}: sources require a task roster")
    result = {}
    defined = {}
    for source in sorted(sources):
        functions = payload[source]
        if not ordinary_agent_source(source) or not isinstance(functions, dict):
            raise ValueError(f"{path}: invalid source entry {source}")
        label = f"{path}: {source}: {DEFINED_FUNCTIONS}"
        names = string_set(functions.get(DEFINED_FUNCTIONS), label)
        if not names or functions.keys() - {DEFINED_FUNCTIONS} - names:
            raise ValueError(f"{label}: expected a non-empty set containing every executed function")
        defined[source] = names
        result[source] = {}
        for name, readers in functions.items():
            if name == DEFINED_FUNCTIONS:
                continue
            measured = string_set(readers, f"{path}: {source}: {name}")
            if not name or not measured or not measured <= tasks.keys():
                raise ValueError(f"{path}: {source}: {name}: invalid readers {sorted(measured - tasks.keys())}")
            result[source][name] = measured
    return CoverageMap(generated_at, tasks, result, defined)


def task_digests(value, path):
    if not isinstance(value, dict):
        legacy_task = f" ({value[0]!r})" if isinstance(value, list) and value else ""
        raise TypeError(f"{path}: expected a task digest mapping{legacy_task}")
    for task, digest in value.items():
        if not re.fullmatch(rf"{TASK_PREFIX}[\w-]+(?::[\w-]+)?", task):
            raise ValueError(f"{path}: invalid acceptance task id {task!r}")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
            raise ValueError(f"{path}: {task}: expected a SHA-256 source digest")
    return value


def string_set(value, label):
    if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
        raise ValueError(f"{label}: expected a list of strings")
    if len(set(value)) != len(value):
        raise ValueError(f"{label}: duplicate entries")
    return set(value)


def greedy_cover(inventory, functions, candidates, required):
    missing = functions.keys() - covers(functions, required)
    gains = {task: {name for name in missing if task in functions[name]} for task in candidates - required}
    selected = set()
    while missing:
        task = min(gains, key=lambda t: (-len(gains[t] & missing), *task_order(inventory, t)))
        selected.add(task)
        missing -= gains.pop(task)
    return selected


def audit_cover(source, family, functions, selected, required, fallbacks):
    if missing_fallbacks := fallbacks - selected:
        raise ValueError(f"{source}: family {family}: missing fallback readers {sorted(missing_fallbacks)}")
    missing = functions.keys() - covers(functions, selected)
    additions = selected - required - fallbacks
    if missing or len(additions) > COVER_BUDGET:
        raise ValueError(
            f"{source}: family {family}: coverage cap {COVER_BUDGET}, needs {len(additions)}, "
            f"uncovered functions {sorted(missing)}"
        )
