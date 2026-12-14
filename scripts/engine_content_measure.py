"""Read the "Engine stands apart from content" milestone from the combat core's source."""

import ast
import subprocess
import sys

from encounter_import_guard import AGENT, ROOT, content_modules, family_vocabulary


def names(node: ast.AST, bound: set[str]) -> list[str]:
    """Identifiers a node spells, leaving out uses of a content module the file imports (counted as imports)."""
    match node:
        case ast.Name(id=name):
            return [] if name in bound else [name]
        case ast.Attribute(attr=name) | ast.keyword(arg=str(name)) | ast.arg(arg=name):
            return [name]
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
            return [name]
    return []


def main() -> None:
    listing = sys.argv[1:] == ["--list"]
    modules = content_modules()
    keys, terms = family_vocabulary()
    paths = sorted(AGENT.glob("combat_*.py"))
    # A reading of 0 must mean the core was cleaned, not that its sources or the pack's registrations went missing.
    if not paths or not modules or not keys or not terms:
        raise SystemExit(
            f"engine measure inputs missing: combat sources={len(paths)} content modules={len(modules)} "
            f"family keys={len(keys)} family terms={len(terms)}"
        )

    def family_named(text: str) -> bool:
        # The family key leads, as content module names do: "grapple_blocked_still_held" means the English word.
        return text.isidentifier() and text.lower().split("_")[0] in keys

    imports, literals, identifiers, used = 0, 0, 0, set()
    for path in paths:
        relative = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        bound = {
            alias.asname or alias.name.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, (ast.Import, ast.ImportFrom))
            for alias in node.names
        }
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)) and getattr(node, "level", 0) == 0:
                for alias in node.names if isinstance(node, ast.Import) else [node]:
                    top = (alias.name if isinstance(node, ast.Import) else node.module or "").split(".")[0]
                    if top in modules:
                        imports += 1
                        used.add(top)
                        listing and print(f"import\t{relative}:{node.lineno}\t{top}")
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                if node.value in terms or family_named(node.value):
                    literals += 1
                    listing and print(f"literal\t{relative}:{node.lineno}\t{node.value}")
            else:
                for name in names(node, bound):
                    if family_named(name):
                        identifiers += 1
                        listing and print(f"identifier\t{relative}:{node.lineno}\t{name}")
    log = subprocess.run(
        [
            "git",
            "log",
            "--since=42.days",
            "--numstat",
            "--format=",
            "--",
            "apps/agent/combat_packet*.py",
        ],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=True,
    ).stdout
    added = sum(int(line.split()[0]) for line in log.splitlines() if line.split() and line.split()[0].isdigit())
    listing or print(
        f"distance={imports + literals + identifiers} imports={imports} modules={len(used)} "
        f"family_literals={literals} family_identifiers={identifiers} packet_lines_added_6w={added}"
    )


if __name__ == "__main__":
    main()
