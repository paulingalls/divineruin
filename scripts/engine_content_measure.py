"""Read the "Engine stands apart from content" milestone from the combat core's source."""

import ast
import subprocess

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
    modules = content_modules()
    keys, terms = family_vocabulary()

    def family_named(text: str) -> bool:
        # The family key leads, as content module names do: "grapple_blocked_still_held" means the English word.
        return text.isidentifier() and text.lower().split("_")[0] in keys

    imports, literals, identifiers, used = 0, 0, 0, set()
    for path in sorted(AGENT.glob("combat_*.py")):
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
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                literals += node.value in terms or family_named(node.value)
            else:
                identifiers += sum(family_named(name) for name in names(node, bound))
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
    print(
        f"distance={imports + literals + identifiers} imports={imports} modules={len(used)} "
        f"family_literals={literals} family_identifiers={identifiers} packet_lines_added_6w={added}"
    )


if __name__ == "__main__":
    main()
