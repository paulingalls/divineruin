"""Read the "Engine stands apart from content" milestone from the combat core's source."""

import ast
import subprocess
import sys
from collections.abc import Callable, Iterator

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


def constant_string(node: ast.AST) -> str | None:
    match node:
        case ast.Constant(value=str(value)):
            return value
        case ast.BinOp(left=left, op=ast.Add(), right=right):
            prefix, suffix = constant_string(left), constant_string(right)
            if prefix is not None and suffix is not None:
                return prefix + suffix
        case ast.FormattedValue(value=expression, conversion=conversion, format_spec=spec):
            value = expression.value if isinstance(expression, ast.Constant) else constant_string(expression)
            if value is None and not isinstance(expression, ast.Constant):
                return None
            pattern = "" if spec is None else constant_string(spec)
            if pattern is not None:
                convert = {ord("s"): str, ord("r"): repr, ord("a"): ascii}.get(conversion)
                try:
                    return format(convert(value) if convert else value, pattern)
                except (TypeError, ValueError, OverflowError):
                    return None
        case (
            ast.JoinedStr(values=parts)
            | ast.Call(
                func=ast.Attribute(value=ast.Constant(value=""), attr="join"),
                args=[ast.List(elts=parts) | ast.Tuple(elts=parts)],
                keywords=[],
            )
        ):
            fragments = []
            for part in parts:
                fragment = constant_string(part)
                if fragment is None:
                    return None
                fragments.append(fragment)
            return "".join(fragments)
    return None


def measured_nodes(node: ast.AST, counted: Callable[[str], bool]) -> Iterator[tuple[ast.AST, str | None]]:
    literal = constant_string(node)
    yield node, literal
    # A folded string that is not a term still walks its parts: "reshape" + "_x" spells "reshape".
    if literal is None or not counted(literal):
        for child in ast.iter_child_nodes(node):
            yield from measured_nodes(child, counted)


def main() -> None:
    listing = sys.argv[1:] == ["--list"]
    modules = content_modules()
    keys, terms, abilities = family_vocabulary()
    paths = sorted([*AGENT.glob("combat_*.py"), *AGENT.glob("creature_*.py")])
    # A reading of 0 must mean the core was cleaned, not that its sources or the pack's registrations went missing.
    if not paths or not modules or not keys or not terms or not abilities:
        raise SystemExit(
            f"engine measure inputs missing: engine sources={len(paths)} content modules={len(modules)} "
            f"family keys={len(keys)} family terms={len(terms)} ability keys={len(abilities)}"
        )

    def family_named(text: str) -> bool:
        # The family key leads, as content module names do: "grapple_blocked_still_held" means the English word.
        return text.isidentifier() and text.lower().split("_")[0] in keys

    ability_tokens = [key.lower().split("_") for key in abilities]

    def ability_named(text: str) -> bool:
        if not text.isidentifier():
            return False
        tokens = text.lower().split("_")
        return any(
            tokens[start : start + len(key)] == key
            for key in ability_tokens
            for start in range(len(tokens) - len(key) + 1)
        )

    def counted_literal(text: str) -> bool:
        return text in terms or family_named(text) or ability_named(text)

    imports, literals, identifiers, used = 0, 0, 0, set()
    for path in paths:
        relative = path.relative_to(ROOT).as_posix()
        if ability_named(path.stem):
            identifiers += 1
            listing and print(f"identifier\t{relative}:0\t{path.name}")
        tree = ast.parse(path.read_text(encoding="utf-8"))
        bound = {
            alias.asname or alias.name.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, (ast.Import, ast.ImportFrom))
            for alias in node.names
        }
        for node, literal in measured_nodes(tree, counted_literal):
            if isinstance(node, (ast.Import, ast.ImportFrom)) and getattr(node, "level", 0) == 0:
                for alias in node.names if isinstance(node, ast.Import) else [node]:
                    top = (alias.name if isinstance(node, ast.Import) else node.module or "").split(".")[0]
                    if top in modules:
                        imports += 1
                        used.add(top)
                        listing and print(f"import\t{relative}:{node.lineno}\t{top}")
            elif literal is not None:
                if counted_literal(literal):
                    literals += 1
                    listing and print(f"literal\t{relative}:{node.lineno}\t{literal}")
            else:
                for name in names(node, bound):
                    if family_named(name) or ability_named(name):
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
