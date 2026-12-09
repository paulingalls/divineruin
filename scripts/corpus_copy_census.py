"""Measure agent modules that embed a majority of an authored ID corpus."""

import argparse
import ast
import json
import subprocess
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPORA = (
    "archetypes",
    "racial_resonance_bonuses",
    "spells",
    "archetype_abilities",
    "role_archetypes",
    "cultures",
)


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True)


def read(path: str, revision: str | None) -> str:
    return git("show", f"{revision}:{path}") if revision else (ROOT / path).read_text()


def production_sources(revision: str | None) -> list[str]:
    paths = (
        git("ls-tree", "-rz", "--name-only", revision, "--", "apps/agent")
        if revision
        else git(
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
            "--",
            "apps/agent",
        )
    )
    return sorted(
        {
            path
            for path in paths.split("\0")
            if path.endswith(".py")
            and not {"tests", ".venv", "generated"}.intersection(Path(path).parts)
            and (revision or (ROOT / path).is_file())
        }
    )


def measure(label: str, revision: str | None) -> int:
    producers = {}
    for kind in CORPORA:
        rows = json.loads(read(f"games/divineruin/content/{kind}.json", revision))
        producers[kind] = {row["id"] for row in rows}
        if not producers[kind]:
            raise ValueError(f"{label}: empty {kind} producer")
    paths = production_sources(revision)
    if not paths:
        raise ValueError(f"{label}: no production sources scanned")
    copies = 0
    for path in paths:
        tree = ast.parse(read(path, revision), filename=path)
        nodes = list(ast.walk(tree))
        docstrings = {
            node.body[0].value
            for node in nodes
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and ast.get_docstring(node) is not None
            and isinstance(node.body[0], ast.Expr)
        }
        literals = {
            node.value: node.lineno
            for node in nodes
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and node not in docstrings
        }
        hits = Counter()
        for kind, ids in producers.items():
            matches = ids.intersection(literals)
            if 2 * len(matches) > len(ids):
                hits[kind] = len(matches)
                print(f"{label}: {path}:{min(literals[key] for key in matches)} {kind} {len(matches)}/{len(ids)}")
        copies += bool(hits)
    print(f"{label}: {copies} module(s) with corpus copies across {len(paths)} production sources")
    return copies


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="A roster split across modules that each hold at most half of the corpus evades this measure.",
    )
    parser.add_argument("--base", required=True)
    parser.add_argument("--expect-base", required=True, type=int)
    parser.add_argument("--expect", required=True, type=int)
    args = parser.parse_args()
    if git("rev-parse", "--verify", f"{args.base}^{{commit}}").strip() != args.base:
        parser.error("--base must be a full commit hash")
    base = measure(args.base, args.base)
    live = measure("live", None)
    return int((base, live) != (args.expect_base, args.expect))


if __name__ == "__main__":
    raise SystemExit(main())
