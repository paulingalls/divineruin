"""Ratchet cross-pack imports of Python test modules."""

import argparse
import ast
import glob
import json
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

from pack_selection import ROOT, TESTS, file_pack

INVENTORY = ROOT / "scripts/pack-test-import-edges.json"
Binding = tuple[str, str | None]
Statement = tuple[str, str, str, tuple[Binding, ...]]


def absolute_from_imports(
    node: ast.AST, scope: tuple[str, ...] = ()
) -> Iterator[tuple[str, str, tuple[Binding, ...], int]]:
    if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
        scope = (*scope, node.name)
    if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
        bindings = tuple((alias.name, alias.asname) for alias in node.names)
        yield ".".join(scope) or "<module>", node.module, bindings, node.lineno
    for child in ast.iter_child_nodes(node):
        yield from absolute_from_imports(child, scope)


def cross_pack_imports() -> Iterator[tuple[Statement, int]]:
    tests = ROOT / TESTS
    paths = sorted(Path(path) for path in glob.glob(str(tests / "**/*.py"), recursive=True))
    if not paths:
        raise ValueError(f"{tests}: pack test import guard requires Python test sources")

    modules = {".".join(path.relative_to(tests).with_suffix("").parts): path for path in paths}
    packs = {path: file_pack(path) for path in paths}
    for path in paths:
        source = path.relative_to(ROOT).as_posix()
        parent = path.parent.relative_to(tests).parts
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=source)
        for scope, module, bindings, lineno in absolute_from_imports(tree):
            target = modules.get(module) or modules.get(".".join((*parent, module)))
            if target and target.name.startswith("test_") and packs[target] != packs[path]:
                yield (
                    (source, scope, target.relative_to(ROOT).as_posix(), bindings),
                    lineno,
                )


def read_inventory() -> Counter[Statement]:
    rows = json.loads(INVENTORY.read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise ValueError(f"{INVENTORY.name}: expected a list of import statements")

    allowed: Counter[Statement] = Counter()
    for row in rows:
        if (
            not isinstance(row, list)
            or len(row) != 4
            or any(not isinstance(value, str) or not value for value in row[:3])
            or not isinstance(row[3], list)
            or not row[3]
        ):
            raise ValueError(f"{INVENTORY.name}: invalid import statement {row!r}")
        source, scope, target, bindings = row
        for binding in bindings:
            if (
                not isinstance(binding, list)
                or len(binding) != 2
                or not isinstance(binding[0], str)
                or not binding[0]
                or (binding[1] is not None and (not isinstance(binding[1], str) or not binding[1]))
            ):
                raise ValueError(f"{INVENTORY.name}: invalid import statement binding {binding!r} in {row!r}")
        allowed[source, scope, target, tuple((name, alias) for name, alias in bindings)] += 1
    return allowed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--measure",
        action="store_true",
        help="Count live edges without checking the inventory",
    )
    if parser.parse_args().measure:
        counts = Counter(statement[0] for statement, _ in cross_pack_imports())
        print(f"distance={counts.total()} files={len(counts)}")
        return 0

    allowed = read_inventory()
    observed: Counter[Statement] = Counter()
    for statement, lineno in cross_pack_imports():
        observed[statement] += 1
        if observed[statement] > allowed[statement]:
            source, scope, target, bindings = statement
            print(f"{source}:{lineno}: unlisted cross-pack import in {scope} from {target}: {bindings}")

    for statement, count in (allowed - observed).items():
        print(f"{INVENTORY.name}: remove {count} stale occurrence(s) of {statement}")
    if observed != allowed:
        return 1

    print(f"distance={observed.total()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
